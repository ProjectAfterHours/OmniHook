"""Setting up Speech Note for dictation (no Flatpak, network or real Speech Note)."""
import importlib

import pytest

from core.services import speech_note_setup as sn


@pytest.fixture
def real():
    # conftest stubs status() for the UI tests; these test the real one.
    return importlib.reload(sn)


def test_ini_set_changes_only_its_lines(tmp_path):
    f = tmp_path / "settings.conf"
    f.write_text('[General]\nnote="Caf\\xe9, hello"\nactions_api_enabled=false\n'
                 'zoom=2\n\n[service]\ndefault_model=en\n')
    sn.ini_set(f, {("General", "actions_api_enabled"): "true",
                   ("General", "desktop_notification_policy"): "0",
                   ("service", "default_model"): "en_fasterwhisper_small",
                   ("service", "enabled_models"): "en_fasterwhisper_small"})
    text = f.read_text()
    assert 'note="Caf\\xe9, hello"' in text           # Speech Note's own line untouched
    assert "actions_api_enabled=true" in text and "zoom=2" in text
    assert "desktop_notification_policy=0" in text
    general, service = text.split("[service]")
    assert "desktop_notification_policy" in general
    assert "default_model=en_fasterwhisper_small" in service
    assert "enabled_models=en_fasterwhisper_small" in service


def test_ini_set_new_file(tmp_path):
    f = tmp_path / "new" / "settings.conf"
    sn.ini_set(f, {("service", "default_model"): "m", ("General", "keep_last_note"): "true"})
    assert f.read_text() == "[General]\nkeep_last_note=true\n\n[service]\ndefault_model=m\n"


def test_pick_model():
    cat = {"models": [{"model_id": "de_fasterwhisper_small", "urls": ["u"]},
                      {"model_id": "en_fasterwhisper_small", "urls": ["e"]}]}
    assert sn.pick_model(cat, "de")["model_id"] == "de_fasterwhisper_small"
    assert sn.pick_model(cat, "fr")["model_id"] == "en_fasterwhisper_small"
    assert sn.pick_model(None, "en")["urls"][0].endswith("model.bin")


def test_status_steps(real, tmp_path, monkeypatch):
    conf = tmp_path / "settings.conf"
    models = tmp_path / "models"
    monkeypatch.setattr(real.dictation, "SETTINGS_FILES", (conf,))
    monkeypatch.setattr(real, "models_dir", lambda: models)
    monkeypatch.setattr(real, "native_installed", lambda: False)
    monkeypatch.setattr(real.shutil, "which", lambda n: "/usr/bin/flatpak" if n == "flatpak" else None)
    have = {"app": False}
    monkeypatch.setattr(real, "flatpak_installed", lambda: have["app"])
    assert real.status() == real.NOT_INSTALLED
    have["app"] = True
    assert real.status() == real.NO_MODEL
    (models / "en_fasterwhisper_small").mkdir(parents=True)
    (models / "en_fasterwhisper_small" / "model.bin").write_bytes(b"x")
    real.ini_set(conf, {("service", "default_model"): "en_fasterwhisper_small"})
    assert real.status() == real.NEEDS_SETUP
    real.configure("en_fasterwhisper_small")
    assert real.status() == real.READY
    text = conf.read_text()
    for line in ("actions_api_enabled=true", "desktop_notification_policy=0",
                 "desktop_notification_details=false", "keep_last_note=true"):
        assert line in text


def test_no_flatpak_is_unavailable(real, monkeypatch):
    monkeypatch.setattr(real.shutil, "which", lambda n: None)
    assert real.status() == real.UNAVAILABLE


def test_settings_card_states(monkeypatch):
    import sys
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv[:1])  # noqa: F841 (kept alive)
    from ui.shell.pages import dictation_card as dc
    st = {"v": sn.NOT_INSTALLED}
    monkeypatch.setattr(sn, "status", lambda: st["v"])
    monkeypatch.setattr(sn, "flatpak_installed", lambda: st["v"] != sn.NOT_INSTALLED)
    card = dc.DictationCard(ctx=None)
    card.show()
    assert card.setup_btn.text() == "Download and set up" and not card.open_btn.isVisibleTo(card)
    st["v"] = sn.NO_MODEL
    card.refresh()
    assert card.setup_btn.text() == "Download speech model" and card.remove_btn.isVisibleTo(card)
    st["v"] = sn.READY
    card.refresh()
    assert not card.setup_btn.isVisibleTo(card) and "Ready" in card.note.text()
    st["v"] = sn.UNAVAILABLE
    card.refresh()
    assert not card.isVisible()


def test_questions_mention_sizes(monkeypatch):
    from ui.shell.pages import dictation_card as dc
    monkeypatch.setattr(sn, "download_size", lambda: "1.2 GB")
    assert "1.2 GB" in dc.question(sn.NOT_INSTALLED) and "260 MB" in dc.question(sn.NOT_INSTALLED)
    assert "260 MB" in dc.question(sn.NO_MODEL)
    assert "closes for a moment" in dc.question(sn.NEEDS_SETUP)
