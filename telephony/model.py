"""Call sessions and the phone's current-call list (+CLCC)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import IntEnum
from typing import Optional


class CallStatus(IntEnum):
    """+CLCC <stat> values (HFP 1.8, 4.32.1)."""
    ACTIVE = 0
    HELD = 1
    DIALING = 2
    ALERTING = 3
    INCOMING = 4
    WAITING = 5
    RESPONSE_HOLD = 6

    @property
    def label(self) -> str:
        return {0: "Active", 1: "On hold", 2: "Dialing", 3: "Ringing", 4: "Incoming",
                5: "Waiting", 6: "Held by network"}[int(self)]

    @property
    def connected(self) -> bool:
        return self in (CallStatus.ACTIVE, CallStatus.HELD, CallStatus.RESPONSE_HOLD)

    @property
    def outgoing_setup(self) -> bool:
        return self in (CallStatus.DIALING, CallStatus.ALERTING)

    @property
    def ringing(self) -> bool:
        return self in (CallStatus.INCOMING, CallStatus.WAITING)


@dataclass(frozen=True)
class ClccEntry:
    index: int
    direction: str          # outgoing | incoming
    status: CallStatus
    mode: int               # 0 voice, 1 data, 2 fax
    multiparty: bool
    number: str = ""
    number_type: Optional[int] = None


_CLCC = re.compile(
    r'^\+CLCC:\s*(\d+)\s*,\s*(\d)\s*,\s*(\d)\s*,\s*(\d)\s*,\s*(\d)'
    r'(?:\s*,\s*"([^"]*)"\s*(?:,\s*(\d+))?)?')


def parse_clcc(line: str) -> Optional[ClccEntry]:
    """Parse one +CLCC line; None if it is malformed (never guess)."""
    m = _CLCC.match((line or "").strip())
    if not m:
        return None
    idx, dirn, stat, mode, mpty, number, ntype = m.groups()
    try:
        status = CallStatus(int(stat))
    except ValueError:
        return None
    return ClccEntry(index=int(idx), direction="incoming" if dirn == "1" else "outgoing",
                     status=status, mode=int(mode), multiparty=mpty == "1",
                     number=number or "", number_type=int(ntype) if ntype else None)


def parse_clcc_lines(lines: list[str]) -> Optional[list[ClccEntry]]:
    """All rows of one reply, or None if any row is malformed (snapshot unusable)."""
    out = []
    for line in lines:
        e = parse_clcc(line)
        if e is None:
            return None
        out.append(e)
    return out


@dataclass(frozen=True)
class CallSession:
    session_id: str
    hfp_index: Optional[int]
    number: str
    name: str
    contact_id: Optional[int]
    direction: str
    status: CallStatus
    multiparty: bool
    conference_id: Optional[str]
    created_at: float                  # monotonic
    connected_at: Optional[float]      # monotonic; first seen connected
    started_known: bool = True         # False if the call predates what we saw
    ended_at: Optional[float] = None

    def duration(self, now: float) -> Optional[int]:
        if self.connected_at is None:
            return None
        return max(0, int(now - self.connected_at))
