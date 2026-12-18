"""Dialing normalisation across regions (core/dialing.py)."""
import pytest

from core.dialing import (
    clean, format_for_display, prepare_dial, region_from_country_code,
    suggest_region, to_e164,
)


def dial(raw, region):
    return prepare_dial(raw, region).number


def kind(raw, region):
    return prepare_dial(raw, region).kind


# ── United States (NANP) ─────────────────────────────────────────────────────

@pytest.mark.parametrize("raw", [
    "3305551234", "330-555-1234", "(330) 555-1234", "330.555.1234",
    "1 330 555 1234", "13305551234", "+1 330 555 1234", "+13305551234",
])
def test_us_formats_normalise_to_e164(raw):
    assert dial(raw, "US") == "+13305551234"


def test_us_eleven_digits_does_not_duplicate_country_code():
    # The bug the old country_code logic had: 1-330… → +11330…
    assert dial("13305551234", "US") == "+13305551234"
    assert dial("1-800-555-0199", "US") == "+18005550199"


def test_us_international_prefix_011():
    assert dial("011 44 20 7946 0958", "US") == "+442079460958"
    assert dial("011359888123456", "US") == "+359888123456"


@pytest.mark.parametrize("raw", ["911"])
def test_us_emergency_sent_as_typed(raw):
    assert dial(raw, "US") == raw
    assert kind(raw, "US") == "emergency"


@pytest.mark.parametrize("raw", ["611", "411", "311"])
def test_us_short_codes_sent_as_typed(raw):
    assert dial(raw, "US") == raw
    assert kind(raw, "US") == "short"


# ── Canada (NANP, same country code as US) ───────────────────────────────────

@pytest.mark.parametrize("raw", ["416 555 0123", "1-416-555-0123", "+1 416 555 0123"])
def test_canada(raw):
    assert dial(raw, "CA") == "+14165550123"


def test_canada_emergency():
    assert dial("911", "CA") == "911"


def test_canadian_number_dialled_from_us():
    assert dial("416-555-0123", "US") == "+14165550123"


# ── Bulgaria ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw", [
    "0888 123 456", "0888123456", "+359 888 123 456", "00359888123456",
    "359888123456",
])
def test_bulgaria_mobile(raw):
    assert dial(raw, "BG") == "+359888123456"


def test_bulgaria_sofia_landline():
    assert dial("02 987 6543", "BG") == "+35929876543"


def test_bulgaria_emergency_112():
    assert dial("112", "BG") == "112"
    assert kind("112", "BG") == "emergency"


def test_bulgaria_international_prefix_00():
    assert dial("00 1 212 555 0100", "BG") == "+12125550100"


# ── United Kingdom ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw", ["020 7946 0958", "02079460958", "+44 20 7946 0958", "00442079460958"])
def test_uk_london(raw):
    assert dial(raw, "GB") == "+442079460958"


def test_uk_mobile():
    assert dial("07700 900123", "GB") == "+447700900123"


@pytest.mark.parametrize("raw", ["999", "112"])
def test_uk_emergency(raw):
    assert dial(raw, "GB") == raw


def test_uk_short_code_nhs_111():
    assert dial("111", "GB") == "111"


# ── Other international formats ──────────────────────────────────────────────

@pytest.mark.parametrize("raw,region,expected", [
    ("030 123456", "DE", "+4930123456"),
    ("01 23 45 67 89", "FR", "+33123456789"),
    ("0412 345 678", "AU", "+61412345678"),
    ("98765 43210", "IN", "+919876543210"),
    ("090-1234-5678", "JP", "+819012345678"),
    ("06 12345678", "NL", "+31612345678"),
    ("+972 50 123 4567", "US", "+972501234567"),   # explicit intl kept, any region
])
def test_other_regions(raw, region, expected):
    assert dial(raw, region) == expected


def test_australia_emergency_000():
    assert dial("000", "AU") == "000"


def test_germany_emergency_110():
    assert dial("110", "DE") == "110"


# ── Explicit international numbers are preserved ─────────────────────────────

def test_explicit_international_kept_regardless_of_region():
    for region in ("US", "BG", "GB", None):
        assert dial("+44 20 7946 0958", region) == "+442079460958"


def test_explicit_international_unparseable_kept():
    assert dial("+99912345", "US") == "+99912345"


def test_double_plus_collapsed():
    assert dial("++44 20 7946 0958", "US") == "+442079460958"


# ── Service / MMI codes ──────────────────────────────────────────────────────

@pytest.mark.parametrize("raw", ["*67", "*#06#", "#31#3305551234", "*86", "*21*5551234#"])
def test_service_codes_sent_verbatim(raw):
    assert dial(raw, "US") == raw
    assert kind(raw, "US") == "service"


# ── No region configured: never guess ────────────────────────────────────────

def test_no_region_sends_as_typed():
    assert dial("0888 123 456", None) == "0888123456"
    assert dial("3305551234", "") == "3305551234"
    assert dial("3305551234", "XX") == "3305551234"   # unknown region treated as none


# ── Junk and edge cases ──────────────────────────────────────────────────────

def test_empty():
    assert dial("", "US") == ""
    assert dial("   ", "US") == ""


def test_letters_become_keypad_digits():
    assert clean("1-800-FLOWERS") == "18003569377"


def test_impossible_number_sent_as_typed():
    assert dial("12", "US") == "12"


def test_pauses_preserved():
    assert clean("3305551234,,1") == "3305551234,,1"


# ── Display and matching helpers ─────────────────────────────────────────────

def test_display_national_for_home_region():
    assert format_for_display("+13305551234", "US") == "(330) 555-1234"


def test_display_international_for_foreign():
    assert format_for_display("+359888123456", "US") == "+359 88 812 3456"


def test_to_e164_for_caller_id_matching():
    assert to_e164("(330) 555-1234", "US") == "+13305551234"
    assert to_e164("0888123456", "BG") == "+359888123456"
    assert to_e164("12", "US") is None


# ── Region selection / migration ─────────────────────────────────────────────

@pytest.mark.parametrize("cc,region", [("1", "US"), ("359", "BG"), ("44", "GB"), ("+49", "DE")])
def test_legacy_country_code_maps_to_region(cc, region):
    assert region_from_country_code(cc) == region


@pytest.mark.parametrize("cc", ["", "abc", "999"])
def test_legacy_country_code_invalid(cc):
    assert region_from_country_code(cc) is None


def test_suggest_region_from_locale(monkeypatch):
    for k in ("LC_TELEPHONE", "LC_ALL", "LC_ADDRESS", "LANG"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LANG", "en_CA.UTF-8")
    monkeypatch.setattr("locale.getlocale", lambda: (None, None))
    assert suggest_region() == "CA"


def test_suggest_region_prefers_lc_telephone(monkeypatch):
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    monkeypatch.setenv("LC_TELEPHONE", "bg_BG.UTF-8")
    assert suggest_region() == "BG"


def test_suggest_region_none_for_c_locale(monkeypatch):
    for k in ("LC_TELEPHONE", "LC_ALL", "LC_ADDRESS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LANG", "C.UTF-8")
    monkeypatch.setattr("locale.getlocale", lambda: (None, None))
    assert suggest_region() is None


# ── Vanity numbers (keypad letters) ──────────────────────────────────────────

@pytest.mark.parametrize("raw,region,expected", [
    ("1-800-GO-CISCO", "US", "+18004624726"),
    ("1800gocisco", "US", "+18004624726"),
    ("1 (800) go-cisco", "US", "+18004624726"),
    ("800-FLOWERS", "US", "+18003569377"),
    ("1-800-FLOWERS-NOW", "US", "+18003569377"),    # extra letters ignored
    ("800 MY APPLE", "US", "+18006927753"),
    ("1-800-GO-CISCO", "CA", "+18004624726"),
    ("+1-800-GO-CISCO", "BG", "+18004624726"),      # explicit international
    ("0800 FLOWERS", "GB", "+448003569377"),
])
def test_vanity_numbers(raw, region, expected):
    assert dial(raw, region) == expected


def test_vanity_without_region_converts_letters_only():
    assert dial("1-800-GO-CISCO", None) == "18004624726"


def test_letters_to_digits_keypad_mapping():
    from core.dialing import letters_to_digits
    assert letters_to_digits("ABC DEF GHI JKL MNO PQRS TUV WXYZ") == \
        "222 333 444 555 666 7777 888 9999"
    assert letters_to_digits("555-0101") == "555-0101"


# ── Extensions ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,number,ext,mode,pause", [
    ("330-555-0101, 123", "+13305550101", "123", "pause", 2),
    ("330-555-0101,,,45", "+13305550101", "45", "pause", 6),
    ("330-555-0101;77", "+13305550101", "77", "wait", 0),
    ("330-555-0101 ext 4410", "+13305550101", "4410", "wait", 0),
    ("330-555-0101 ext. 9", "+13305550101", "9", "wait", 0),
    ("330-555-0101 x123", "+13305550101", "123", "wait", 0),
    ("+44 20 7946 0958 ext 22", "+442079460958", "22", "wait", 0),
    ("1-800-GO-CISCO x5", "+18004624726", "5", "wait", 0),
])
def test_extensions(raw, number, ext, mode, pause):
    from core.dialing import prepare_dial
    p = prepare_dial(raw, "US")
    assert (p.number, p.extension, p.extension_mode, p.pause_seconds) == (number, ext, mode, pause)
    assert p.display.endswith(f"ext. {ext}")


@pytest.mark.parametrize("raw", ["911", "*#06#", "1-800-SAX", "x12", "555 x1"])
def test_not_extensions(raw):
    from core.dialing import prepare_dial
    assert prepare_dial(raw, "US").extension == ""
