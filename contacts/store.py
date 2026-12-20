"""
SQLite contact and call-log store.
Thread-safe: uses a single connection with check_same_thread=False + a lock.
"""
from __future__ import annotations

import logging
import re
import sqlite3
import threading
from pathlib import Path
from typing import Optional

from contacts.models import CallLog, Contact, vcard_numbers

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS contacts (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    phone_uid               TEXT UNIQUE NOT NULL,
    display_name            TEXT NOT NULL DEFAULT '',
    phone_number            TEXT NOT NULL DEFAULT '',
    phone_number_normalized TEXT NOT NULL DEFAULT '',
    custom_name             TEXT,
    last_synced             TEXT,
    raw_vcard               TEXT,
    photo_data              BLOB
);

CREATE INDEX IF NOT EXISTS idx_contacts_number
    ON contacts (phone_number_normalized);

CREATE TABLE IF NOT EXISTS call_log (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    direction    TEXT CHECK(direction IN ('incoming','outgoing','missed')) NOT NULL,
    number       TEXT NOT NULL,
    contact_id   INTEGER REFERENCES contacts(id),
    started_at   TEXT NOT NULL,
    duration_sec INTEGER NOT NULL DEFAULT 0,
    source_uid   TEXT                -- set for phone-synced entries; prevents duplicates
);

CREATE INDEX IF NOT EXISTS idx_call_log_number
    ON call_log (number);

-- Every number on a contact (the first-listed one is also in contacts), so
-- caller ID and call history match a mobile listed after a work number.
CREATE TABLE IF NOT EXISTS contact_numbers (
    contact_id        INTEGER NOT NULL,
    number_normalized TEXT NOT NULL,
    position          INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_contact_numbers_number
    ON contact_numbers (number_normalized);

-- Favorites that aren't contacts: just a number (starred from Recents).
CREATE TABLE IF NOT EXISTS favorite_numbers (
    number_key TEXT PRIMARY KEY,         -- see number_key(): last 10 digits
    number     TEXT NOT NULL,            -- as it was starred, for calling
    added_at   TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


_LATIN_TO_CYR = [
    # Multi-char sequences first (order matters)
    ("shch", "щ"), ("sch", "щ"),
    ("zh",   "ж"), ("ch",  "ч"), ("sh", "ш"),
    ("ts",   "ц"), ("yu",  "ю"), ("ya", "я"),
    ("yo",   "ё"), ("ye",  "е"),
    # Single chars
    ("a", "а"), ("b", "б"), ("v", "в"), ("g", "г"), ("d", "д"),
    ("e", "е"), ("z", "з"), ("i", "и"), ("y", "й"), ("k", "к"),
    ("l", "л"), ("m", "м"), ("n", "н"), ("o", "о"), ("p", "п"),
    ("r", "р"), ("s", "с"), ("t", "т"), ("u", "у"), ("f", "ф"),
    ("h", "х"), ("c", "к"), ("j", "й"), ("q", "к"), ("x", "кс"),
    ("w", "в"),
]


def _latin_to_cyrillic(text: str) -> str:
    """Transliterate a lowercase Latin string to Cyrillic. Returns '' if the
    input contains no Latin letters (already Cyrillic or digits)."""
    if not any("a" <= ch <= "z" for ch in text):
        return ""
    result = ""
    i = 0
    while i < len(text):
        matched = False
        for lat, cyr in _LATIN_TO_CYR:
            if text[i:i + len(lat)] == lat:
                result += cyr
                i += len(lat)
                matched = True
                break
        if not matched:
            result += text[i]
            i += 1
    return result


class ContactStore:
    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(
            str(db_path), check_same_thread=False, timeout=10
        )
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._init_schema()

    def _init_schema(self):
        with self._lock, self._conn:
            self._conn.executescript(SCHEMA)
            # Migrations
            cols = [r[1] for r in self._conn.execute("PRAGMA table_info(contacts)").fetchall()]
            if "photo_data" not in cols:
                self._conn.execute("ALTER TABLE contacts ADD COLUMN photo_data BLOB")
            if "is_favorite" not in cols:
                self._conn.execute("ALTER TABLE contacts ADD COLUMN is_favorite INTEGER NOT NULL DEFAULT 0")
            # photo_data is the phone's picture (refreshed on every sync);
            # user_photo is one chosen in OmniHook, shown instead of it.
            if "user_photo" not in cols:
                self._conn.execute("ALTER TABLE contacts ADD COLUMN user_photo BLOB")
            # A number chosen as the contact's default; kept across syncs.
            if "default_number" not in cols:
                self._conn.execute("ALTER TABLE contacts ADD COLUMN default_number TEXT")
            log_cols = [r[1] for r in self._conn.execute("PRAGMA table_info(call_log)").fetchall()]
            if "source_uid" not in log_cols:
                self._conn.execute("ALTER TABLE call_log ADD COLUMN source_uid TEXT")
            self._conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_call_log_source_uid "
                "ON call_log (source_uid) WHERE source_uid IS NOT NULL"
            )
            # Fill contact_numbers once for contacts saved before it existed.
            if not self._conn.execute("SELECT 1 FROM contact_numbers LIMIT 1").fetchone():
                for r in self._conn.execute(
                        "SELECT id, phone_number, raw_vcard FROM contacts").fetchall():
                    self._index_numbers(r["id"], r["phone_number"], r["raw_vcard"])

    def _index_numbers(self, contact_id: int, primary: str, raw_vcard: Optional[str]) -> None:
        """(Re)write contact_numbers for one contact. Caller holds the lock."""
        self._conn.execute("DELETE FROM contact_numbers WHERE contact_id = ?", (contact_id,))
        seen = set()
        for n in [primary or ""] + vcard_numbers(raw_vcard):
            norm = Contact.normalize_number(n)
            if norm and norm not in seen:
                seen.add(norm)
                self._conn.execute(
                    "INSERT INTO contact_numbers (contact_id, number_normalized, position) "
                    "VALUES (?, ?, ?)", (contact_id, norm, len(seen) - 1))

    def has_phone_photos(self) -> bool:
        with self._lock:
            return bool(self._conn.execute(
                "SELECT 1 FROM contacts WHERE photo_data IS NOT NULL LIMIT 1").fetchone())

    def numbers_for(self, contact_id: int) -> list[str]:
        """Normalized numbers of a contact, first-listed first."""
        with self._lock:
            return [r[0] for r in self._conn.execute(
                "SELECT number_normalized FROM contact_numbers WHERE contact_id = ? "
                "ORDER BY position", (contact_id,)).fetchall()]

    # ── Contacts ──────────────────────────────────────────────────────────────

    def upsert_contact(self, contact: Contact, keep_photo: bool = False) -> int:
        """Insert or update a contact. Preserves custom_name and a picture you
        chose (user_photo); the phone's picture (photo_data) follows the phone,
        unless keep_photo (a sync that brought no pictures at all)."""
        normalized = Contact.normalize_number(contact.phone_number)
        with self._lock, self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO contacts
                    (phone_uid, display_name, phone_number, phone_number_normalized,
                     last_synced, raw_vcard, photo_data)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(phone_uid) DO UPDATE SET
                    display_name            = excluded.display_name,
                    phone_number            = excluded.phone_number,
                    phone_number_normalized = excluded.phone_number_normalized,
                    last_synced             = excluded.last_synced,
                    raw_vcard               = excluded.raw_vcard,
                    photo_data              = CASE
                        WHEN ? THEN COALESCE(photo_data, excluded.photo_data)
                        ELSE excluded.photo_data
                    END
                """,
                (
                    contact.phone_uid,
                    contact.display_name,
                    contact.phone_number,
                    normalized,
                    contact.last_synced,
                    contact.raw_vcard,
                    contact.photo_data,
                    1 if keep_photo else 0,
                ),
            )
            cid = self._get_id_by_uid(contact.phone_uid)
            self._index_numbers(cid, contact.phone_number, contact.raw_vcard)
            return cid

    def _get_id_by_uid(self, uid: str) -> int:
        row = self._conn.execute(
            "SELECT id FROM contacts WHERE phone_uid = ?", (uid,)
        ).fetchone()
        return row["id"] if row else -1

    def rename_contact(self, contact_id: int, name: Optional[str]) -> None:
        """Set or clear a custom display name."""
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE contacts SET custom_name = ? WHERE id = ?",
                (name, contact_id),
            )

    def delete_contact(self, contact_id: int) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM contacts WHERE id = ?", (contact_id,))
            self._conn.execute("DELETE FROM contact_numbers WHERE contact_id = ?", (contact_id,))

    def get_all(self) -> list[Contact]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM contacts ORDER BY is_favorite DESC, COALESCE(custom_name, display_name) COLLATE NOCASE"
            ).fetchall()
        return [self._row_to_contact(r) for r in rows]

    def toggle_favorite(self, contact_id: int) -> bool:
        """Flip is_favorite for a contact. Returns the new state."""
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT is_favorite FROM contacts WHERE id = ?", (contact_id,)
            ).fetchone()
            if not row:
                return False
            new_val = 0 if row[0] else 1
            self._conn.execute(
                "UPDATE contacts SET is_favorite = ? WHERE id = ?", (new_val, contact_id)
            )
            return bool(new_val)

    # ── favorites that aren't contacts ──
    @staticmethod
    def number_key(number: str) -> str:
        """Same key for +1 330 555 0100 and (330) 555-0100: the last 10 digits."""
        digits = re.sub(r"\D", "", number or "")
        return digits[-10:]

    def favorite_numbers(self) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT number FROM favorite_numbers ORDER BY added_at, number").fetchall()
        return [r["number"] for r in rows]

    def is_favorite_number(self, number: str) -> bool:
        key = self.number_key(number)
        if not key:
            return False
        with self._lock:
            return self._conn.execute(
                "SELECT 1 FROM favorite_numbers WHERE number_key = ?", (key,)).fetchone() is not None

    def set_favorite_number(self, number: str, on: bool) -> None:
        key = self.number_key(number)
        if not key:
            return
        with self._lock, self._conn:
            if on:
                self._conn.execute(
                    "INSERT OR IGNORE INTO favorite_numbers (number_key, number) VALUES (?, ?)",
                    (key, number.strip()))
            else:
                self._conn.execute("DELETE FROM favorite_numbers WHERE number_key = ?", (key,))

    def lookup_by_number(self, number: str) -> Optional[Contact]:
        import logging as _log
        log = _log.getLogger(__name__)

        normalized = Contact.normalize_number(number)
        digits_only = normalized.lstrip("+")   # strip leading + for alternate matching

        # Every number on a contact counts (contact_numbers); a contact's
        # first-listed number wins when two contacts share one.
        q = ("SELECT c.* FROM contact_numbers n JOIN contacts c ON c.id = n.contact_id "
             "WHERE n.number_normalized {} ? ORDER BY n.position, c.id LIMIT 1")
        with self._lock:
            # 1. Exact normalized match
            row = self._conn.execute(q.format("="), (normalized,)).fetchone()

            # 2. Exact match on digits-only form (handles missing/extra + prefix)
            if not row:
                row = self._conn.execute(q.format("="), (digits_only,)).fetchone()

            # 3. Suffix match — try decreasing suffix lengths (9, 8, 7 digits)
            #    to handle country-code prefix differences
            if not row:
                for suffix_len in (9, 8, 7):
                    if len(digits_only) >= suffix_len:
                        row = self._conn.execute(
                            q.format("LIKE"), (f"%{digits_only[-suffix_len:]}",)).fetchone()
                        if row:
                            break

        if row:
            log.debug("lookup_by_number(%r) → %s", number, row["display_name"])
        else:
            log.info("lookup_by_number(%r) → no match (normalized=%r)", number, normalized)
        return self._row_to_contact(row) if row else None

    def get_contact_by_id(self, contact_id: int) -> Optional[Contact]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM contacts WHERE id = ?", (contact_id,)
            ).fetchone()
        return self._row_to_contact(row) if row else None

    def search(self, query: str) -> list[Contact]:
        # Use Python's Unicode-aware casefold for the query, and filter in
        # Python for name matching so Cyrillic/accented chars work correctly.
        # Also generate a Cyrillic transliteration of the Latin query so that
        # typing "marian" finds "Мариан".
        q_cf = query.casefold()
        q_cyrillic = _latin_to_cyrillic(q_cf)
        q_num = f"%{query}%"
        with self._lock:
            rows = self._conn.execute(
                """SELECT * FROM contacts
                   WHERE phone_number LIKE ?
                   ORDER BY COALESCE(custom_name, display_name) COLLATE NOCASE""",
                (q_num,),
            ).fetchall()
            all_rows = self._conn.execute(
                "SELECT * FROM contacts ORDER BY COALESCE(custom_name, display_name) COLLATE NOCASE"
            ).fetchall()
        seen = {r["id"] for r in rows}
        for r in all_rows:
            if r["id"] in seen:
                continue
            name = (r["custom_name"] or r["display_name"] or "").casefold()
            if q_cf in name or (q_cyrillic and q_cyrillic in name):
                rows = list(rows) + [r]
                seen.add(r["id"])
        return [self._row_to_contact(r) for r in rows]

    def count(self) -> int:
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0]

    def set_default_number(self, contact_id: int, number: Optional[str]) -> None:
        """The number to use for this contact (None: back to the mobile)."""
        with self._lock, self._conn:
            self._conn.execute("UPDATE contacts SET default_number = ? WHERE id = ?",
                               (number or None, contact_id))

    def set_contact_photo(self, contact_id: int, photo_data: Optional[bytes]) -> None:
        """A picture chosen in OmniHook (None: go back to the phone's)."""
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE contacts SET user_photo = ? WHERE id = ?",
                (photo_data, contact_id),
            )

    @staticmethod
    def _row_to_contact(row) -> Contact:
        keys = row.keys()
        return Contact(
            id=row["id"],
            phone_uid=row["phone_uid"],
            display_name=row["display_name"],
            phone_number=row["phone_number"],
            phone_number_normalized=row["phone_number_normalized"],
            custom_name=row["custom_name"],
            is_favorite=bool(row["is_favorite"]) if "is_favorite" in keys else False,
            last_synced=row["last_synced"],
            raw_vcard=row["raw_vcard"],
            photo_data=((row["user_photo"] if "user_photo" in keys else None)
                        or (row["photo_data"] if "photo_data" in keys else None)),
            own_photo=bool("user_photo" in keys and row["user_photo"]),
            default_number=(row["default_number"] or "") if "default_number" in keys else "",
        )

    # ── Call log ──────────────────────────────────────────────────────────────

    def log_call(
        self,
        direction: str,
        number: str,
        started_at: str,
        duration_sec: int = 0,
        contact_id: Optional[int] = None,
    ) -> int:
        with self._lock, self._conn:
            cur = self._conn.execute(
                """INSERT INTO call_log
                   (direction, number, contact_id, started_at, duration_sec)
                   VALUES (?, ?, ?, ?, ?)""",
                (direction, number, contact_id, started_at, duration_sec),
            )
            return cur.lastrowid

    def update_call_duration(self, call_id: int, duration_sec: int):
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE call_log SET duration_sec = ? WHERE id = ?",
                (duration_sec, call_id),
            )

    def update_call_direction(self, call_id: int, direction: str):
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE call_log SET direction = ? WHERE id = ?",
                (direction, call_id),
            )

    def update_call_number(self, call_id: int, number: str, contact_id: Optional[int]):
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE call_log SET number = ?, contact_id = ? WHERE id = ?",
                (number, contact_id, call_id),
            )

    def update_call_contact(self, call_id: int, contact_id: int):
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE call_log SET contact_id = ? WHERE id = ?",
                (contact_id, call_id),
            )

    def upsert_call_log(self, entry: CallLog) -> bool:
        """Insert a phone-synced call log entry. Skips duplicates by source_uid.
        Returns True if a new row was inserted."""
        if not entry.source_uid:
            return False
        contact = self.lookup_by_number(entry.number) if entry.number else None
        contact_id = contact.id if contact else entry.contact_id
        with self._lock, self._conn:
            cur = self._conn.execute(
                """INSERT OR IGNORE INTO call_log
                   (direction, number, contact_id, started_at, duration_sec, source_uid)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (entry.direction, entry.number, contact_id,
                 entry.started_at, entry.duration_sec, entry.source_uid),
            )
            return cur.rowcount > 0

    def get_call_log_for_number(
        self, number: str, limit: int = 50, contact_id: int | None = None
    ) -> list[CallLog]:
        normalized = Contact.normalize_number(number)
        suffix = normalized[-7:] if len(normalized) >= 7 else normalized
        with self._lock:
            if contact_id is not None:
                rows = self._conn.execute(
                    """SELECT * FROM call_log
                       WHERE contact_id = ?
                          OR number = ?
                          OR number LIKE ?
                       ORDER BY started_at DESC LIMIT ?""",
                    (contact_id, number, f"%{suffix}", limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """SELECT * FROM call_log
                       WHERE number = ?
                          OR number LIKE ?
                       ORDER BY started_at DESC LIMIT ?""",
                    (number, f"%{suffix}", limit),
                ).fetchall()
        return [
            CallLog(
                id=r["id"], direction=r["direction"], number=r["number"],
                contact_id=r["contact_id"], started_at=r["started_at"],
                duration_sec=r["duration_sec"],
                source_uid=r["source_uid"] if "source_uid" in r.keys() else None,
            )
            for r in rows
        ]

    def get_call_log_for_contact(self, contact_id: int, limit: int = 50) -> list[CallLog]:
        """Calls linked to the contact or made to/from any of its numbers."""
        nums = self.numbers_for(contact_id)
        conds, args = ["contact_id = ?"], [contact_id]
        for n in nums:
            d = n.lstrip("+")
            if len(d) >= 7:
                conds.append("number LIKE ?")
                args.append(f"%{d[-7:]}")
            else:
                conds.append("number = ?")
                args.append(n)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM call_log WHERE {' OR '.join(conds)} "
                "ORDER BY started_at DESC LIMIT ?", (*args, limit)).fetchall()
        return [
            CallLog(
                id=r["id"], direction=r["direction"], number=r["number"],
                contact_id=r["contact_id"], started_at=r["started_at"],
                duration_sec=r["duration_sec"],
                source_uid=r["source_uid"] if "source_uid" in r.keys() else None,
            )
            for r in rows
        ]

    def get_call_log(self, limit: int = 100) -> list[CallLog]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM call_log ORDER BY started_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [
            CallLog(
                id=r["id"],
                direction=r["direction"],
                number=r["number"],
                contact_id=r["contact_id"],
                started_at=r["started_at"],
                duration_sec=r["duration_sec"],
            )
            for r in rows
        ]

    def close(self):
        self._conn.close()
