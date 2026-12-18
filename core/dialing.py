"""
Telephone-number handling for dialing and display.

All region-specific behaviour comes from Google's libphonenumber metadata via
the `phonenumbers` package; nothing here is hard-coded to any one country.

Rules for what gets sent to the phone (``prepare_dial``):

  * Service / MMI codes containing ``*`` or ``#`` (``*67``, ``*#06#``,
    ``#31#5551234``) are sent exactly as typed — the phone interprets them.
  * Emergency numbers (911, 112, 999, 000, …) are sent as typed digits.
    Never prefixed: some networks reject ``+1911``.
  * Short codes valid for the region (611, 311, 116 123, …) are sent as typed.
  * Explicit international numbers (``+…``) are preserved; formatted to E.164
    when parseable, otherwise sent cleaned but unchanged.
  * International dialing prefixes for the region (``011`` in NANP, ``00``
    in most of the world) are understood and converted to ``+``.
  * Ordinary national numbers are normalised to E.164 using the configured
    region, which strips national prefixes (``0`` in BG/GB, ``1`` in NANP)
    and never duplicates the country code.
  * Anything that does not parse as a possible number is sent cleaned, as
    typed — we never invent digits.
  * With no region configured, numbers are sent as typed (cleaned).
"""
from __future__ import annotations

import locale
import logging
import os
import re
from dataclasses import dataclass
from typing import Optional

import phonenumbers as _pn
from phonenumbers import PhoneNumberFormat, shortnumberinfo as _short

logger = logging.getLogger(__name__)

# Characters a user may type in a number that carry no dialing meaning
_SEPARATORS = re.compile(r"[\s\-\.\(\)/]")
# Characters the phone accepts in ATD: digits, + * #, and , ; for pauses
_DIALABLE = re.compile(r"[^0-9+*#,;]")


@dataclass(frozen=True)
class DialPlan:
    """What to send to the phone, and why."""
    number: str          # string for ATD<number>;
    kind: str            # e164 | international | emergency | short | service | raw
    display: str         # human-friendly rendering for the UI
    extension: str = ""        # digits to send as keypad tones once connected
    extension_mode: str = ""   # "pause": send automatically; "wait": user sends it
    pause_seconds: int = 0     # for "pause": 2 s per comma, like a phone


_LETTER = re.compile(r"[A-Za-z]")


def has_letters(raw: str) -> bool:
    return bool(_LETTER.search(raw or ""))


def letters_to_digits(raw: str) -> str:
    """Keypad letters to digits (ITU E.161): 1-800-GO-CISCO → 1-800-46-24726."""
    if not has_letters(raw):
        return raw or ""
    return _pn.convert_alpha_characters_in_number(raw)


def clean(raw: str) -> str:
    """Letters to keypad digits, then strip separators and anything undialable."""
    s = _SEPARATORS.sub("", letters_to_digits(raw))
    return _DIALABLE.sub("", s)


def _trim_vanity(digits: str, region: Optional[str]) -> str:
    """Vanity numbers often spell more letters than the number has digits
    (1-800-FLOWERS-NOW); drop trailing extras until the number is valid."""
    for end in range(len(digits), 0, -1):
        try:
            n = _pn.parse(digits[:end], region)
        except _pn.NumberParseException:
            continue
        if _pn.is_valid_number(n):
            return digits[:end]
        if end < len(digits) - 6:
            break
    return digits


def is_valid_region(region: Optional[str]) -> bool:
    return bool(region) and region.upper() in _pn.SUPPORTED_REGIONS


_EXTENSION = re.compile(
    r"(?:(?P<commas>,+)|(?P<wait>;)|(?:(?<=[\d\s.)\-])|^)\s*(?:ext(?:ension)?\.?|x|#)\s*)"
    r"\s*(?P<ext>[0-9*#]+)\s*$", re.IGNORECASE)


def split_extension(raw: str) -> tuple[str, str, str, int]:
    """Split a trailing extension off the number.

    "800-555-0100, 123"      → pause 2 s, then send 123 automatically
    "800-555-0100,,,123"     → pause 6 s, then send
    "800-555-0100;123"       → wait for the user to press Send
    "800-555-0100 ext 123", "x123", "#123" → wait for the user
    Returns (base, extension, mode, pause_seconds).
    """
    raw = raw or ""
    m = _EXTENSION.search(raw)
    if not m:
        return raw, "", "", 0
    base = raw[:m.start()]
    if len(re.sub(r"\D", "", letters_to_digits(base))) < 7:
        return raw, "", "", 0           # too short to be a number with an extension
    if m.group("commas"):
        return base, m.group("ext"), "pause", 2 * len(m.group("commas"))
    return base, m.group("ext"), "wait", 0


def prepare_dial(raw: str, region: Optional[str]) -> DialPlan:
    """Turn user input into the string to dial. See module docstring."""
    base, ext, mode, pause = split_extension(raw)
    plan = _prepare(base, region)
    if ext and plan.number and plan.kind != "service":
        display = f"{plan.display} ext. {ext}"
        return DialPlan(plan.number, plan.kind, display, ext, mode, pause)
    if ext:                       # not a number an extension can follow
        return _prepare(raw, region)
    return plan


def _prepare(raw: str, region: Optional[str]) -> DialPlan:
    cleaned = clean(raw)
    region = region.upper() if is_valid_region(region) else None
    if has_letters(raw):
        cleaned = _trim_vanity(cleaned, region)

    if not cleaned:
        return DialPlan("", "raw", "")

    # Service / MMI / supplementary codes: the phone handles these itself.
    if "*" in cleaned or "#" in cleaned:
        return DialPlan(cleaned, "service", cleaned)

    if cleaned.startswith("+"):
        return _international(cleaned)

    if region is None:
        return DialPlan(cleaned, "raw", cleaned)

    if _short.is_emergency_number(cleaned, region):
        return DialPlan(cleaned, "emergency", cleaned)

    try:
        parsed = _pn.parse(cleaned, region)
    except _pn.NumberParseException:
        return DialPlan(cleaned, "raw", cleaned)

    # Short codes (carrier services, helplines): dial as typed.
    if _short.is_valid_short_number_for_region(parsed, region) and not _pn.is_valid_number(parsed):
        return DialPlan(cleaned, "short", cleaned)

    if _pn.is_possible_number(parsed):
        e164 = _pn.format_number(parsed, PhoneNumberFormat.E164)
        return DialPlan(e164, "e164", format_for_display(e164, region))

    return DialPlan(cleaned, "raw", cleaned)


def _international(cleaned: str) -> DialPlan:
    # Keep only one leading +; digits after it are the user's explicit intent.
    body = "+" + cleaned.lstrip("+")
    try:
        parsed = _pn.parse(body, None)
        if _pn.is_possible_number(parsed):
            e164 = _pn.format_number(parsed, PhoneNumberFormat.E164)
            return DialPlan(e164, "international", format_for_display(e164, None))
    except _pn.NumberParseException:
        pass
    return DialPlan(body, "international", body)


def format_for_display(number: str, region: Optional[str]) -> str:
    """National format for numbers in the user's region, international otherwise."""
    if not number:
        return ""
    region = region.upper() if is_valid_region(region) else None
    try:
        parsed = _pn.parse(number, region)
    except _pn.NumberParseException:
        return number
    if not _pn.is_possible_number(parsed):
        return number
    if region and _pn.region_code_for_number(parsed) == region:
        return _pn.format_number(parsed, PhoneNumberFormat.NATIONAL)
    return _pn.format_number(parsed, PhoneNumberFormat.INTERNATIONAL)


def to_e164(number: str, region: Optional[str]) -> Optional[str]:
    """E.164 form of a full number (for matching caller ID to contacts), or None."""
    region = region.upper() if is_valid_region(region) else None
    try:
        parsed = _pn.parse(clean(number), region)
    except _pn.NumberParseException:
        return None
    if not _pn.is_possible_number(parsed):
        return None
    return _pn.format_number(parsed, PhoneNumberFormat.E164)


# ── Region selection ──────────────────────────────────────────────────────────

def region_from_country_code(country_code: str) -> Optional[str]:
    """Map a legacy ``country_code`` setting ("1", "359") to a region ("US", "BG")."""
    try:
        cc = int(str(country_code).strip().lstrip("+"))
    except ValueError:
        return None
    region = _pn.region_code_for_country_code(cc)
    return region if region and region != "ZZ" else None


def suggest_region() -> Optional[str]:
    """Best guess at the user's region from the OS locale (for confirmation only)."""
    candidates = [os.environ.get(k, "") for k in ("LC_TELEPHONE", "LC_ALL", "LC_ADDRESS", "LANG")]
    try:
        candidates.append(locale.getlocale()[0] or "")
    except ValueError:
        pass
    for loc in candidates:
        m = re.match(r"^[a-z]{2,3}_([A-Z]{2})", loc or "")
        if m and is_valid_region(m.group(1)):
            return m.group(1)
    return None


def region_choices() -> list[tuple[str, str, int]]:
    """(region, display name, calling code) for every supported region, sorted by name."""
    out = []
    for r in _pn.SUPPORTED_REGIONS:
        out.append((r, _territory_name(r), _pn.country_code_for_region(r)))
    out.sort(key=lambda t: t[1])
    return out


def _territory_name(region: str) -> str:
    try:
        from PyQt6.QtCore import QLocale
        terr = QLocale.codeToTerritory(region)
        name = QLocale.territoryToString(terr)
        if name and name not in ("Default", "AnyTerritory", "AnyCountry"):
            return name
    except Exception:
        pass
    return region
