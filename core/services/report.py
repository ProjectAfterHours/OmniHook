"""A problem report that's safe to post: phone numbers, Bluetooth addresses,
emails and contact names are replaced before it leaves the computer."""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Iterable

ISSUES = "https://github.com/ProjectAfterHours/OmniHook/issues/new"


def issue_url(title: str = "") -> str:
    """The new-issue page, with a title filled in if given (no personal data:
    callers pass only version numbers and fixed text)."""
    if not title:
        return ISSUES
    from urllib.parse import quote
    return f"{ISSUES}?title={quote(title)}"

# also BlueZ's dev_AA_BB_… paths, where "_" joins it to the word before
_MAC = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{2}(?:[:_-][0-9A-Fa-f]{2}){5}(?![0-9A-Fa-f])")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# 7+ digits, allowing the spaces, dots, dashes and brackets numbers are written with
_NUMBER = re.compile(r"(?<![\w.])\+?\(?\d(?:[\s().-]*\d){6,}")
# adb serials and similar long hex/alphanumeric ids
_SERIAL = re.compile(r"\b(?=[A-Za-z0-9]*\d)(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]{12,}\b")


_DATE = re.compile(r"\d{4}-\d{2}-\d{2}\b")


def _number(m: re.Match) -> str:
    # report and log timestamps (2026-12-22 20:37) aren't phone numbers
    return m.group() if _DATE.match(m.group()) else "<number>"


def redact(text: str, names: Iterable[str] = ()) -> str:
    text = _MAC.sub("<bt-address>", text)
    text = _EMAIL.sub("<email>", text)
    text = _NUMBER.sub(_number, text)
    text = _SERIAL.sub("<id>", text)
    # longest first, so "Ann Lee" goes before "Ann"; very short names would hit ordinary words
    for n in sorted({n.strip() for n in names if n and len(n.strip()) >= 3}, key=len, reverse=True):
        text = re.sub(rf"(?<!\w){re.escape(n)}(?!\w)", "<contact>", text, flags=re.IGNORECASE)
    return text


def save(text: str, folder: Path | None = None) -> Path:
    folder = folder or Path.home()
    p = folder / time.strftime("omnihook-report-%Y%m%d-%H%M%S.txt")
    p.write_text(text)
    return p
