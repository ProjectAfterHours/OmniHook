"""Contact edits and search for the UI. All store writes go through here."""
from __future__ import annotations

import re
import time
import uuid
from typing import Optional

from contacts.models import CallLog, Contact
from core import dialing


class ContactService:
    def __init__(self, store, state):
        self._store = store
        self._state = state

    # ── Reads ────────────────────────────────────────────────────────────────
    def all(self) -> list[Contact]:
        return self._store.get_all()

    def favorites(self) -> list[Contact]:
        return [c for c in self._store.get_all() if c.is_favorite]

    def get(self, contact_id: int) -> Optional[Contact]:
        return self._store.get_contact_by_id(contact_id)

    def lookup(self, number: str) -> Optional[Contact]:
        return self._store.lookup_by_number(number) if number else None

    def history(self, contact: Contact, limit: int = 10) -> list[CallLog]:
        if contact.id is None:
            return []
        if hasattr(self._store, "get_call_log_for_contact"):
            return self._store.get_call_log_for_contact(contact.id, limit=limit)
        if not contact.phone_number:
            return []
        return self._store.get_call_log_for_number(
            contact.phone_number, limit=limit, contact_id=contact.id)

    def recent_calls(self, limit: int = 300) -> list[CallLog]:
        return self._store.get_call_log(limit=limit)

    # ── Writes ───────────────────────────────────────────────────────────────
    def _changed(self):
        self._state.contacts_changed.emit()

    def toggle_favorite(self, contact_id: int) -> bool:
        fav = self._store.toggle_favorite(contact_id)
        self._changed()
        return fav

    # ── favorites that aren't contacts ──
    def is_favorite_number(self, number: str) -> bool:
        return self._store.is_favorite_number(number)

    def toggle_favorite_number(self, number: str) -> bool:
        on = not self._store.is_favorite_number(number)
        self._store.set_favorite_number(number, on)
        self._changed()
        return on

    def favorite_numbers(self) -> list[str]:
        """Starred numbers that aren't contacts. One that has since become a
        contact (added here, or synced from the phone) moves to that contact."""
        out = []
        for number in self._store.favorite_numbers():
            c = self.lookup(number)
            if c is None:
                out.append(number)
                continue
            if not c.is_favorite and c.id is not None:
                self._store.toggle_favorite(c.id)
            self._store.set_favorite_number(number, False)
        return out

    def rename(self, contact_id: int, name: Optional[str]) -> None:
        self._store.rename_contact(contact_id, (name or "").strip() or None)
        self._changed()

    def set_default_number(self, contact_id: int, number: Optional[str]) -> None:
        self._store.set_default_number(contact_id, number)
        self._changed()

    def set_photo(self, contact_id: int, data: Optional[bytes]) -> None:
        """Your own picture for the contact; None goes back to the phone's."""
        self._store.set_contact_photo(contact_id, data)
        self._changed()

    def delete(self, contact_id: int) -> None:
        self._store.delete_contact(contact_id)
        self._changed()

    def add(self, name: str, number: str) -> int:
        c = Contact(
            phone_uid=f"__manual_{uuid.uuid4().hex}__",
            display_name=name.strip(),
            phone_number=number.strip(),
            phone_number_normalized=Contact.normalize_number(number),
            last_synced=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        )
        cid = self._store.upsert_contact(c)
        self._changed()
        return cid


def matches(contact: Contact, query: str, region: Optional[str]) -> bool:
    """Name substring, or number match in any format (digits or E.164)."""
    q = (query or "").strip()
    if not q:
        return True
    if q.casefold() in (contact.effective_name or "").casefold():
        return True
    digits = re.sub(r"\D", "", q)
    if len(digits) >= 2:
        num_digits = re.sub(r"\D", "", contact.phone_number or "")
        if digits in num_digits:
            return True
        e164 = dialing.to_e164(q, region)
        if e164 and e164 == dialing.to_e164(contact.phone_number or "", region):
            return True
    return False


def last_synced(contacts) -> "Optional[float]":
    """Wall-clock time of the most recent phone sync recorded on contacts."""
    from core.services.history import parse_utc
    best = None
    for c in contacts:
        if c.last_synced and not (c.phone_uid or "").startswith("__manual_"):
            d = parse_utc(c.last_synced)
            if d and (best is None or d.timestamp() > best):
                best = d.timestamp()
    return best
