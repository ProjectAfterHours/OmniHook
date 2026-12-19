"""
Contact suggestions for the dialer.

Matches what the user is typing — a name, part of a name, an organisation,
or digits of a number — against the synced contact database, and ranks the
results using favourites and call history. Pure Python, no Qt widgets.

The index is built once from the store and rebuilt only when contacts or the
call log change (the UI calls `invalidate()`), so typing stays instant with
thousands of contacts.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Iterable, Optional

from core import dialing

_TEL = re.compile(r"^(?:item\d+\.)?TEL([^:]*):(.+)$", re.IGNORECASE | re.MULTILINE)
_ORG = re.compile(r"^ORG[^:]*:(.+)$", re.IGNORECASE | re.MULTILINE)
_TYPE_WORDS = {
    "CELL": "Mobile", "MOBILE": "Mobile", "IPHONE": "Mobile",
    "HOME": "Home", "WORK": "Work", "MAIN": "Main", "PAGER": "Pager",
    "FAX": "Fax", "OTHER": "Other", "VOICE": "",
}


@dataclass(frozen=True)
class PhoneEntry:
    number: str          # as stored / in the vCard
    digits: str          # digits only
    e164: str            # normalised, if it parses
    label: str           # Mobile, Home, Work, …


@dataclass
class Suggestion:
    contact_id: int
    name: str
    number: str
    label: str
    organization: str
    favorite: bool
    score: float
    reason: str          # name | organization | number | favorite | recent
    contact: object = field(default=None, repr=False)


@dataclass
class _Entry:
    contact: object
    name: str
    words: list[str]
    org: str
    phones: list[PhoneEntry]


def phone_entries(contact, region: Optional[str]) -> list[PhoneEntry]:
    """Every number on the contact with its type (Mobile, Home, Work…)."""
    out: list[PhoneEntry] = []
    seen: set[str] = set()
    for params, value in _TEL.findall(contact.raw_vcard or ""):
        value = value.strip()
        if value.lower().startswith("tel:"):
            value = value[4:]
        types = [t for t in re.split(r"[;,=]", params.upper()) if t in _TYPE_WORDS]
        label = next((_TYPE_WORDS[t] for t in types if _TYPE_WORDS[t]), "")
        _add(out, seen, value, label, region)
    if contact.phone_number:
        _add(out, seen, contact.phone_number, "", region)
    return out


def preferred_entry(contact, region: Optional[str]) -> Optional[PhoneEntry]:
    """The number to use when one is needed: the one chosen as the contact's
    default (if it's still on the contact), else the mobile, else the first
    that isn't a fax, else the first."""
    entries = phone_entries(contact, region)
    chosen = re.sub(r"\D", "", getattr(contact, "default_number", "") or "")
    if chosen:
        for e in entries:
            if e.digits == chosen or (len(chosen) >= 7 and e.digits.endswith(chosen[-10:])):
                return e
    for e in entries:
        if e.label == "Mobile":
            return e
    for e in entries:
        if e.label != "Fax":
            return e
    return entries[0] if entries else None


def preferred_number(contact, region: Optional[str]) -> str:
    e = preferred_entry(contact, region)
    return e.number if e else (contact.phone_number or "")


def _add(out, seen, number, label, region):
    digits = re.sub(r"\D", "", number)
    if not digits:
        return
    e164 = dialing.to_e164(number, region) or ""
    key = e164 or digits
    if key in seen:
        return
    seen.add(key)
    out.append(PhoneEntry(number, digits, e164, label))


def organization(contact) -> str:
    m = _ORG.search(contact.raw_vcard or "")
    return m.group(1).replace(";", " ").strip() if m else ""


class SuggestionIndex:
    def __init__(self, contacts_source, calls_source=None, region: Optional[str] = None):
        """contacts_source(): list[Contact]; calls_source(): list[CallLog]."""
        self._contacts_source = contacts_source
        self._calls_source = calls_source or (lambda: [])
        self.region = region
        self._entries: Optional[list[_Entry]] = None
        self._recent: dict[str, tuple[int, float]] = {}

    def invalidate(self):
        self._entries = None

    def set_region(self, region: Optional[str]):
        if region != self.region:
            self.region = region
            self.invalidate()

    # ── build ──
    def _build(self):
        entries = []
        for c in self._contacts_source():
            name = c.effective_name or ""
            words = [w.casefold() for w in re.split(r"[\s,.\-_/()]+", name) if w]
            org = organization(c)
            entries.append(_Entry(c, name, words, org, phone_entries(c, self.region)))
        self._entries = entries
        recent: dict[str, tuple[int, float]] = {}
        horizon = time.time() - 90 * 86400
        for log in self._calls_source():
            ts = _epoch(log.started_at)
            if ts and ts < horizon:
                continue
            key = dialing.to_e164(log.number, self.region) or re.sub(r"\D", "", log.number or "")
            if not key:
                continue
            n, last = recent.get(key, (0, 0.0))
            recent[key] = (n + 1, max(last, ts or 0.0))
        self._recent = recent

    def _recency(self, phone: PhoneEntry) -> float:
        n, last = self._recent.get(phone.e164 or phone.digits, (0, 0.0))
        if not n:
            return 0.0
        age_days = max(0.0, (time.time() - last) / 86400) if last else 90
        return min(12.0, 3.0 * n) + max(0.0, 10.0 - age_days / 3)

    # ── query ──
    def suggest(self, query: str, limit: int = 8) -> list[Suggestion]:
        if self._entries is None:
            self._build()
        q = (query or "").strip()
        if not q:
            return self._top(limit)

        letters = re.sub(r"[^A-Za-z]", "", q)
        starts_like_number = bool(re.match(r"^[\s(]*[+\d]", q))
        digits = re.sub(r"\D", "", dialing.letters_to_digits(q) if starts_like_number else q)
        e164 = dialing.to_e164(q, self.region) if starts_like_number else None
        qf = q.casefold()
        qwords = [w for w in re.split(r"\s+", qf) if w]

        out: list[Suggestion] = []
        for e in self._entries:
            best: Optional[tuple[float, str, PhoneEntry]] = None
            primary = e.phones[0] if e.phones else None
            # names (first, last, any word) and organisation
            if letters and not starts_like_number:
                s = _name_score(e.words, e.name.casefold(), qwords, qf)
                if s:
                    best = (s, "name", primary)
                elif e.org and (os := _name_score(e.org.casefold().split(), e.org.casefold(),
                                                   qwords, qf)):
                    best = (os - 15, "organization", primary)
            # numbers: whole or partial
            if len(digits) >= 3 and (starts_like_number or not letters):
                for ph in e.phones:
                    if e164 and ph.e164 and e164 == ph.e164:
                        s = 100.0
                    elif digits in ph.digits:
                        s = 50.0 + min(20.0, len(digits) * 2) - (3 if not ph.digits.endswith(digits) else 0)
                        if ph.digits.startswith(digits) or ph.digits.endswith(digits):
                            s += 5
                    else:
                        continue
                    if best is None or s > best[0]:
                        best = (s, "number", ph)
            if best is None or best[2] is None:
                continue
            score, reason, ph = best
            fav = bool(getattr(e.contact, "is_favorite", False))
            score += (15 if fav else 0) + self._recency(ph)
            out.append(self._make(e, ph, score, reason, fav))
        out.sort(key=lambda s: (-s.score, s.name.casefold()))
        return out[:limit]

    def _top(self, limit: int) -> list[Suggestion]:
        """No query: favourites first, then people you call most."""
        out = []
        for e in self._entries or []:
            if not e.phones:
                continue
            fav = bool(getattr(e.contact, "is_favorite", False))
            ph = max(e.phones, key=self._recency)
            rec = self._recency(ph)
            if not fav and not rec:
                continue
            out.append(self._make(e, ph, (30 if fav else 0) + rec,
                                  "favorite" if fav else "recent", fav))
        out.sort(key=lambda s: (-s.score, s.name.casefold()))
        return out[:limit]

    @staticmethod
    def _make(e: _Entry, ph: PhoneEntry, score: float, reason: str, fav: bool) -> Suggestion:
        return Suggestion(contact_id=e.contact.id, name=e.name, number=ph.number,
                          label=ph.label, organization=e.org, favorite=fav,
                          score=score, reason=reason, contact=e.contact)


def _name_score(words: Iterable[str], full: str, qwords: list[str], q: str) -> float:
    words = list(words)
    if not q:
        return 0.0
    if full.startswith(q):
        return 70.0
    if qwords and all(any(w.startswith(qw) for w in words) for qw in qwords):
        return 65.0 if len(qwords) > 1 else 60.0
    if len(q) >= 3 and q in full:
        return 40.0
    return 0.0


def _epoch(iso: str) -> Optional[float]:
    if not iso:
        return None
    try:
        from core.services.history import parse_utc
        return parse_utc(iso).timestamp()
    except Exception:
        return None
