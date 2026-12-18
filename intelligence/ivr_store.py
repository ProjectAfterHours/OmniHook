"""Local knowledge of phone menus, per number and menu position.

Stored on this computer only (~/.config/handsfree/ivr.db). Keeps option
keys and labels (digit runs already removed), never audio or transcripts.
A menu position is the keys pressed since the call connected ("" = first
menu, "2" = after pressing 2, "2>1" = then 1).
"""
from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from intelligence.ivr import MenuOption

SCHEMA = """
CREATE TABLE IF NOT EXISTS menu_option (
    number      TEXT NOT NULL,
    path        TEXT NOT NULL,
    key         TEXT NOT NULL,
    label       TEXT NOT NULL,
    person      INTEGER NOT NULL DEFAULT 0,
    first_seen  REAL NOT NULL,
    last_seen   REAL NOT NULL,
    times_heard INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (number, path, key)
);
"""
STALE_DAYS = 180


@dataclass(frozen=True)
class KnownOption:
    key: str
    label: str
    person: bool
    last_seen: float
    times_heard: int


class IvrStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(self.path), check_same_thread=False)
        self._db.executescript(SCHEMA)
        self._db.commit()

    def close(self):
        with self._lock:
            self._db.close()

    def remember(self, number: str, path: str, options: list[MenuOption], now: Optional[float] = None):
        if not number or not options:
            return
        now = now or time.time()
        with self._lock:
            for o in options:
                if o.repeat:
                    continue
                self._db.execute(
                    "INSERT INTO menu_option(number, path, key, label, person, first_seen, last_seen) "
                    "VALUES (?,?,?,?,?,?,?) ON CONFLICT(number, path, key) DO UPDATE SET "
                    "label=excluded.label, person=excluded.person, last_seen=excluded.last_seen, "
                    "times_heard=times_heard+1",
                    (number, path, o.key, o.label, int(o.person), now, now))
            self._db.commit()

    def known(self, number: str, path: str = "", now: Optional[float] = None) -> list[KnownOption]:
        now = now or time.time()
        cutoff = now - STALE_DAYS * 86400
        with self._lock:
            rows = self._db.execute(
                "SELECT key, label, person, last_seen, times_heard FROM menu_option "
                "WHERE number=? AND path=? AND last_seen>=? ORDER BY key", (number, path, cutoff)).fetchall()
        return [KnownOption(k, label, bool(p), ls, n) for k, label, p, ls, n in rows]

    def forget(self, number: Optional[str] = None) -> int:
        with self._lock:
            if number:
                cur = self._db.execute("DELETE FROM menu_option WHERE number=?", (number,))
            else:
                cur = self._db.execute("DELETE FROM menu_option")
            self._db.commit()
            return cur.rowcount

    def count(self) -> int:
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM menu_option").fetchone()[0]
