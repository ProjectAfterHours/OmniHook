"""[dial] region setting: defaults, migration from country_code, persistence."""
import pytest

import core.config as cfgmod
from core.config import Config, set_config_value


@pytest.fixture
def cfgdir(tmp_path, monkeypatch):
    monkeypatch.setattr(cfgmod, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(cfgmod, "CONFIG_FILE", tmp_path / "config.toml")
    return tmp_path


def load_with(cfgdir, text):
    (cfgdir / "config.toml").write_text(text)
    return Config.load()


# ── No hard-coded country ────────────────────────────────────────────────────

def test_fresh_install_has_no_region(cfgdir):
    c = Config.load()                       # writes the default template
    assert c.dial.region == ""
    text = (cfgdir / "config.toml").read_text()
    assert "359" not in text
    assert 'country_code = ' not in text
    assert 'region = ""' in text


def test_dataclass_default_has_no_region():
    assert Config().dial.region == ""


# ── Upgrades preserve the user's setting ─────────────────────────────────────

@pytest.mark.parametrize("cc,region", [("1", "US"), ("44", "GB"), ("49", "DE")])
def test_legacy_country_code_migrates(cfgdir, cc, region):
    c = load_with(cfgdir, f'[dial]\ncountry_code = "{cc}"\nstrip_leading_zero = false\n')
    assert c.dial.region == region
    assert c.dial.region_needs_confirmation is False


def test_legacy_359_kept_but_flagged_for_confirmation(cfgdir):
    # 359 was the shipped default, so it may not be the user's real choice.
    c = load_with(cfgdir, '[dial]\ncountry_code = "359"\nstrip_leading_zero = true\n')
    assert c.dial.region == "BG"
    assert c.dial.region_needs_confirmation is True


def test_empty_legacy_country_code_means_no_region(cfgdir):
    c = load_with(cfgdir, '[dial]\ncountry_code = ""\n')
    assert c.dial.region == ""


def test_explicit_region_wins_over_legacy(cfgdir):
    c = load_with(cfgdir, '[dial]\nregion = "ca"\ncountry_code = "359"\n')
    assert c.dial.region == "CA"
    assert c.dial.region_needs_confirmation is False


def test_invalid_region_falls_back_to_legacy(cfgdir):
    c = load_with(cfgdir, '[dial]\nregion = "XX"\ncountry_code = "1"\n')
    assert c.dial.region == "US"


def test_other_sections_untouched_by_migration(cfgdir):
    c = load_with(cfgdir, '[audio]\ncall_volume = 55\n[dial]\ncountry_code = "1"\n')
    assert c.audio.call_volume == 55


# ── Saving ───────────────────────────────────────────────────────────────────

def test_save_region_writes_dial_section_only(cfgdir):
    original = (
        '[audio]\nregion = "keep-me"\ncall_volume = 70\n\n'
        '[dial]\ncountry_code = "359"\nstrip_leading_zero = true\n\n'
        '[ui]\ntheme = "Light"\n'
    )
    c = load_with(cfgdir, original)
    c.save_dial_region("us")
    text = (cfgdir / "config.toml").read_text()
    assert 'region = "keep-me"' in text            # other section's same key untouched
    assert 'theme = "Light"' in text
    reloaded = Config.load()
    assert reloaded.dial.region == "US"
    assert reloaded.dial.region_needs_confirmation is False


def test_save_region_replaces_existing(cfgdir):
    c = load_with(cfgdir, '[dial]\nregion = "GB"\n')
    c.save_dial_region("BG")
    text = (cfgdir / "config.toml").read_text()
    assert text.count("region =") == 1
    assert Config.load().dial.region == "BG"


def test_set_config_value_creates_missing_section(cfgdir):
    (cfgdir / "config.toml").write_text('[ui]\ntheme = "Light"\n')
    set_config_value("dial", "region", "CA")
    assert Config.load().dial.region == "CA"


def test_set_config_value_types(cfgdir):
    (cfgdir / "config.toml").write_text("[ui]\n")
    set_config_value("ui", "flag", True)
    set_config_value("ui", "n", 3)
    set_config_value("ui", "s", 'a"b')
    import tomllib
    data = tomllib.loads((cfgdir / "config.toml").read_text())
    assert data["ui"] == {"flag": True, "n": 3, "s": 'a"b'}


# ── App uses the region for dialing ──────────────────────────────────────────

class _FakeApp:
    from core.app import HandsFreeApp as _A
    _format_dial_number = _A._format_dial_number

    def __init__(self, region):
        self._cfg = Config()
        self._cfg.dial.region = region


@pytest.mark.parametrize("region,raw,expected", [
    ("US", "1-330-555-1234", "+13305551234"),
    ("US", "911", "911"),
    ("BG", "0888 123 456", "+359888123456"),
    ("", "0888 123 456", "0888123456"),
    ("US", "*67 330 555 1234", "*673305551234"),
])
def test_app_format_dial_number(region, raw, expected):
    assert _FakeApp(region)._format_dial_number(raw) == expected
