"""Transcript → what to dial. Deterministic and conservative.

"call bob chen on mobile", "dial five five five one two one two",
"phone mom at work", "call one eight hundred go cisco", "plus forty four ..."

Contact names are matched by word similarity against first, last, full and
nick names. If the best match isn't clearly ahead, every close match is
returned as a candidate and the user picks; voice never dials on its own.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import Iterable, Optional

from intelligence.numbers import parse_spoken_number, parse_vanity

VERBS = ("call", "dial", "phone", "ring", "telephone", "get me", "connect me to", "call up")
POLITE = ("please", "can you", "could you", "would you", "hey", "ok", "okay", "handsfree", "omnihook", "omni hook")
TYPE_WORDS = {"mobile": "Mobile", "cell": "Mobile", "cellphone": "Mobile", "cell phone": "Mobile",
              "home": "Home", "house": "Home", "work": "Work", "office": "Work", "business": "Work",
              "main": "Main"}
MATCH_MIN = 0.78           # word similarity to count as a match
CLEAR_LEAD = 0.12          # how far ahead the best match must be to skip choosing


@dataclass(frozen=True)
class ContactRef:
    contact_id: int
    name: str
    numbers: tuple                      # ((label, number), ...)
    nickname: str = ""


@dataclass
class Parsed:
    kind: str                           # number | contact | unknown
    number: str = ""
    name_query: str = ""
    number_type: str = ""               # Mobile / Home / Work / Main
    matches: list = field(default_factory=list)   # [(score, ContactRef)]


def normalise(text: str) -> str:
    t = text.lower().strip()
    t = re.sub(r"[^\w\s+*#'-]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    changed = True
    while changed:
        changed = False
        for p in POLITE:
            if t.startswith(p + " "):
                t, changed = t[len(p) + 1:], True
        for v in sorted(VERBS, key=len, reverse=True):
            if t.startswith(v + " "):
                t, changed = t[len(v) + 1:], True
                break
        if t.endswith(" please"):
            t, changed = t[:-7], True
    return t.strip()


def _split_type(t: str) -> tuple[str, str]:
    for word in sorted(TYPE_WORDS, key=len, reverse=True):
        for prep in ("on", "at", "on the", "at the", "on their", "at their", "on his", "on her",
                     "at his", "at her", "on my", "at my"):
            suffix = f" {prep} {word}"
            if t.endswith(suffix):
                return t[: -len(suffix)].strip(), TYPE_WORDS[word]
        if t.endswith(f" {word}") and len(t.split()) > 1 and word in ("mobile", "cell", "cellphone", "work", "office", "home"):
            return t[: -len(word) - 1].strip(), TYPE_WORDS[word]
    return t, ""


def _word_score(query_words: list[str], name: str) -> float:
    words = [w for w in re.split(r"[\s.'-]+", name.lower()) if w]
    if not words or not query_words:
        return 0.0
    full = difflib.SequenceMatcher(None, " ".join(query_words), " ".join(words)).ratio()
    # every query word must be close to some name word
    per = []
    for q in query_words:
        per.append(max(difflib.SequenceMatcher(None, q, w).ratio() for w in words))
    words_score = min(per) if per else 0.0
    if len(query_words) == 1:
        # one word: first name, last name or nickname alone
        return words_score * 0.97
    return max(full, words_score)


def match_contacts(query: str, contacts: Iterable[ContactRef]) -> list:
    q = [w for w in query.split() if w]
    out = []
    for c in contacts:
        s = max(_word_score(q, c.name), _word_score(q, c.nickname) if c.nickname else 0.0)
        if s >= MATCH_MIN:
            out.append((round(s, 3), c))
    out.sort(key=lambda x: (-x[0], x[1].name))
    return out


CALL_WORDS = {"call", "dial", "phone", "ring", "colin", "collin", "calling"}


def parse(transcript: str, contacts: Iterable[ContactRef] = ()) -> Parsed:
    contacts = list(contacts)
    p = _parse(transcript, contacts)
    if p.kind != "unknown":
        return p
    # The start of speech is easily clipped or padded ("i'll bob chen",
    # "uh call mom", "colin bob chen" for "call in…"). Retry from just after
    # a call word, then without the first one or two words.
    words = transcript.lower().split()
    tries = []
    for i, w in enumerate(words[:3]):
        if w in CALL_WORDS:
            tries.append(words[i + 1:])
    tries += [words[1:], words[2:]]
    for rest in tries:
        if len(rest) >= 1 and rest != words:
            q = _parse(" ".join(rest), contacts)
            if q.kind != "unknown":
                return q
    return p


def _parse(transcript: str, contacts) -> Parsed:
    t = normalise(transcript)
    if not t:
        return Parsed("unknown")
    n = parse_spoken_number(t)
    if n is not None:
        return Parsed("number", number=n.dial_string)
    v = parse_vanity(t)
    if v is not None:
        return Parsed("number", number=v)
    name, ntype = _split_type(t)
    matches = match_contacts(name, contacts)
    if not matches:
        return Parsed("unknown", name_query=name, number_type=ntype)
    return Parsed("contact", name_query=name, number_type=ntype, matches=matches)


def pick_number(c: ContactRef, number_type: str) -> tuple[str, str, bool]:
    """(number, label, exact) for the requested type, or the first number."""
    if number_type:
        for label, number in c.numbers:
            if label == number_type:
                return number, label, True
    if c.numbers:
        label, number = c.numbers[0]
        return number, label, not number_type
    return "", "", False


def resolve(p: Parsed) -> tuple[Optional[ContactRef], list[ContactRef]]:
    """(single clear contact, or None and the candidates to choose from)."""
    if p.kind != "contact" or not p.matches:
        return None, []
    best_score, best = p.matches[0]
    rest = [c for s, c in p.matches[1:] if best_score - s < CLEAR_LEAD]
    if not rest:
        return best, []
    return None, [best] + rest
