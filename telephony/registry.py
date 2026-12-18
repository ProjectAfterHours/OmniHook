"""Stable call sessions reconciled from the phone's call-list snapshots.

HFP indexes are reused after calls end, so a session is matched by index
*and* number/direction; a mismatch means a new call. Calls are only removed
when a complete, successful snapshot no longer lists them.
"""
from __future__ import annotations

import itertools
from dataclasses import replace
from typing import Callable, Optional

from telephony.model import CallSession, CallStatus, ClccEntry

CONFERENCE = "conference"


class CallRegistry:
    def __init__(self, identify: Optional[Callable[[str], tuple[str, Optional[int]]]] = None):
        """identify(number) -> (name, contact_id) from the contact database."""
        self._identify = identify or (lambda n: ("", None))
        self._sessions: dict[str, CallSession] = {}
        self._ids = itertools.count(1)
        self.ended: list[CallSession] = []

    @property
    def calls(self) -> tuple[CallSession, ...]:
        return tuple(sorted(self._sessions.values(), key=lambda s: (s.hfp_index or 0, s.created_at)))

    def clear(self):
        self._sessions.clear()

    def reconcile(self, entries: list[ClccEntry], now: float, first_sync: bool = False):
        """Apply a complete snapshot. Returns (added, changed, ended) session ids."""
        added, changed, ended = [], [], []
        unmatched = dict(self._sessions)
        for e in entries:
            s = self._match(e, unmatched)
            if s is None:
                name, cid = self._identify(e.number) if e.number else ("", None)
                connected = e.status.connected
                s = CallSession(
                    session_id=f"call-{next(self._ids)}", hfp_index=e.index, number=e.number,
                    name=name, contact_id=cid, direction=e.direction, status=e.status,
                    multiparty=e.multiparty, conference_id=CONFERENCE if e.multiparty else None,
                    created_at=now, connected_at=now if connected else None,
                    started_known=not (first_sync and connected))
                self._sessions[s.session_id] = s
                added.append(s.session_id)
                continue
            unmatched.pop(s.session_id)
            new = s
            if e.number and e.number != s.number:
                name, cid = self._identify(e.number)
                new = replace(new, number=e.number, name=name, contact_id=cid)
            if e.status.connected and new.connected_at is None:
                new = replace(new, connected_at=now)
            new = replace(new, status=e.status, multiparty=e.multiparty, hfp_index=e.index,
                          conference_id=CONFERENCE if e.multiparty else None)
            if new != s:
                self._sessions[s.session_id] = new
                changed.append(s.session_id)
        for sid, s in unmatched.items():
            self.ended.append(replace(s, ended_at=now))
            del self._sessions[sid]
            ended.append(sid)
        self.ended = self.ended[-20:]
        return added, changed, ended

    @staticmethod
    def _same_call(s: CallSession, e: ClccEntry) -> bool:
        if s.direction != e.direction:
            return False
        if s.number and e.number and s.number != e.number:
            return False
        # A call never goes back from connected to ringing/dialing.
        if s.status.connected and (e.status.ringing or e.status.outgoing_setup):
            return False
        return True

    def _match(self, e: ClccEntry, pool: dict[str, CallSession]) -> Optional[CallSession]:
        for s in pool.values():
            if s.hfp_index == e.index and self._same_call(s, e):
                return s
        return None

    # ── views ──
    def by_status(self, *statuses: CallStatus) -> list[CallSession]:
        return [s for s in self.calls if s.status in statuses]

    def get(self, session_id: str) -> Optional[CallSession]:
        return self._sessions.get(session_id)
