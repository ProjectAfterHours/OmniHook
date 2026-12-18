"""Spoken phone numbers → dial strings. Deterministic; no guessing.

Handles the ways people read numbers aloud:
  "five five five one two one two"          → 5551212
  "oh" / "o" / "zero" / "nought"             → 0
  "double five", "triple zero"               → 55, 000
  "plus forty four twenty ..."               → +4420...
  "eight hundred", "eighteen hundred"        → 800, 1800
  "five thousand" (rare, e.g. extensions)    → 5000
  "star", "pound" / "hash", "extension 22"   → *, #, ext. 22
  letters after digits ("one eight hundred go cisco") are kept for vanity dialing

Returns None when any word isn't part of a number, so "call mom" is never
turned into digits.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

UNITS = {"zero": 0, "oh": 0, "o": 0, "nought": 0, "naught": 0, "one": 1, "two": 2, "three": 3,
         "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9}
TEENS = {"ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
         "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
        "eighty": 80, "ninety": 90}
REPEAT = {"double": 2, "triple": 3, "treble": 3, "quadruple": 4}
FILLER = {"and", "uh", "um", "dash", "hyphen", "point", "the", "number", "is"}
SYMBOLS = {"star": "*", "asterisk": "*", "pound": "#", "hash": "#", "hashtag": "#", "sharp": "#"}
EXTENSION = {"extension", "ext", "x"}
# Vosk sometimes hears these for digits
HOMOPHONES = {"won": "one", "to": "two", "too": "two", "for": "four", "fore": "four", "ate": "eight",
              "niner": "nine", "tree": "three", "fife": "five", "sex": "six"}


@dataclass(frozen=True)
class SpokenNumber:
    digits: str          # what to dial, e.g. "+442079460958" or "18004624726"
    extension: str = ""

    @property
    def dial_string(self) -> str:
        return f"{self.digits} ext {self.extension}" if self.extension else self.digits


def _tokens(text: str) -> list[str]:
    text = text.lower().replace("-", " ").replace(",", " ")
    text = re.sub(r"(\d)", r" \1 ", text)          # "555 1212" → digits as tokens
    return [HOMOPHONES.get(t, t) for t in re.findall(r"[a-z]+|\d|[+*#]", text)]


def _read(tokens: list[str]) -> Optional[str]:
    out = []
    i = 0
    n = len(tokens)
    while i < n:
        t = tokens[i]
        if t in FILLER:
            i += 1
            continue
        if t.isdigit():
            out.append(t)
            i += 1
            continue
        if t in ("+", "plus"):
            if out:
                return None                       # "+" only at the start
            out.append("+")
            i += 1
            continue
        if t in ("*", "#"):
            out.append(t)
            i += 1
            continue
        if t in SYMBOLS:
            out.append(SYMBOLS[t])
            i += 1
            continue
        if t in REPEAT:
            if i + 1 >= n or tokens[i + 1] not in UNITS and not tokens[i + 1].isdigit():
                return None
            d = tokens[i + 1]
            out.append(str(UNITS.get(d, d)) * REPEAT[t])
            i += 2
            continue
        if t in TENS:
            val = TENS[t]
            if i + 1 < n and tokens[i + 1] in UNITS and UNITS[tokens[i + 1]] != 0 \
                    and tokens[i + 1] not in ("oh", "o"):
                val += UNITS[tokens[i + 1]]
                i += 1
            i += 1
            out.append(_scale(str(val), tokens, i))
            i = _skip_scale(tokens, i)
            continue
        if t in TEENS:
            i += 1
            out.append(_scale(str(TEENS[t]), tokens, i))
            i = _skip_scale(tokens, i)
            continue
        if t in UNITS:
            i += 1
            if t in ("o", "oh"):
                out.append("0")
                continue
            out.append(_scale(str(UNITS[t]), tokens, i))
            i = _skip_scale(tokens, i)
            continue
        return None
    s = "".join(out)
    return s if any(ch.isdigit() for ch in s) else None


def _scale(value: str, tokens: list[str], i: int) -> str:
    """'eight hundred' → 800, 'eighteen hundred' → 1800, 'five thousand' → 5000."""
    if i < len(tokens) and tokens[i] == "hundred":
        return value + "00"
    if i < len(tokens) and tokens[i] == "thousand":
        return value + "000"
    return value


def _skip_scale(tokens: list[str], i: int) -> int:
    return i + 1 if i < len(tokens) and tokens[i] in ("hundred", "thousand") else i


def parse_spoken_number(text: str) -> Optional[SpokenNumber]:
    """The whole text must be a number (optionally with an extension)."""
    tokens = _tokens(text)
    if not tokens:
        return None
    ext = ""
    for j, t in enumerate(tokens):
        if t in EXTENSION and j > 0:
            ext = _read(tokens[j + 1:]) or ""
            if not ext or not ext.isdigit():
                return None
            tokens = tokens[:j]
            break
    digits = _read(tokens)
    if digits is None:
        return None
    count = sum(ch.isdigit() for ch in digits)
    if count < 2:
        return None
    return SpokenNumber(digits, ext)


_LETTER_WORDS = re.compile(r"^[a-z]{2,}$")


def parse_vanity(text: str) -> Optional[str]:
    """'one eight hundred go cisco' → '1800GOCISCO' (keypad letters are dialled later)."""
    tokens = _tokens(text)
    for cut in range(len(tokens), 0, -1):
        head = _read(tokens[:cut])
        rest = tokens[cut:]
        if head and rest and all(_LETTER_WORDS.match(w) and w not in UNITS and w not in TENS
                                 and w not in TEENS for w in rest):
            letters = "".join(w.upper() for w in rest)
            if sum(ch.isdigit() for ch in head) >= 1 and len(letters) >= 3:
                return head + letters
            return None
    return None
