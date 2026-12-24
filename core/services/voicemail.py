"""Voicemail: the carrier's mailbox, reached by calling it.

Visual voicemail lives inside the phone's Phone app; Bluetooth gives a
computer no way to read it. Calling the mailbox reaches the same messages,
and listening there marks them heard in the visual list too. Bluetooth also
doesn't say which number the mailbox is, so it's a setting: for most US
carriers your own number works (T-Mobile, AT&T, Verizon); Verizon also uses
*86.
"""
from __future__ import annotations

import re

from core.config import load_pref, save_pref

PREF = "voicemail_number"
HINT = "Usually your own phone number; on Verizon also *86"


def clean(text: str) -> str:
    """Only what a phone keypad can dial: digits, + * # (spaces, dashes and
    brackets dropped)."""
    return re.sub(r"[^0-9+*#]", "", text or "")


def number() -> str:
    return clean(load_pref(PREF, "") or "")


def set_number(text: str) -> str:
    n = clean(text)
    save_pref(PREF, n)
    return n
