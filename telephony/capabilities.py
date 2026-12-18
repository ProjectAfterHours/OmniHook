"""What the phone supports, and which call operations make sense right now.

Capabilities come from the handshake: the phone's +BRSF feature bits and its
+CHLD=? list. Operations are offered only when the phone advertises them AND
the current calls make them meaningful. Anything unsafe in the current state
(e.g. "decline waiting" while a call is held, because AT+CHLD=0 would also
drop the held call) is shown disabled with the reason.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Optional

from telephony.model import CallSession, CallStatus

# AG feature bits (HFP 1.8 +BRSF)
AG_THREE_WAY = 1 << 0
AG_ENHANCED_CALL_STATUS = 1 << 6      # AT+CLCC
AG_ENHANCED_CALL_CONTROL = 1 << 7     # AT+CHLD=1x / 2x


CHLD_BITS = {"0": 1, "1": 2, "1x": 4, "2": 8, "2x": 16, "3": 32, "4": 64}


def chld_mask(modes) -> int:
    """+CHLD=? modes -> bitmask ("11", "12"… count as "1x")."""
    mask = 0
    for m in modes:
        m = m.strip()
        key = m if m in CHLD_BITS else (m[0] + "x" if len(m) > 1 and m[0] in "12" else None)
        mask |= CHLD_BITS.get(key, 0)
    return mask


def chld_modes(mask: int) -> list[str]:
    return [k for k, b in CHLD_BITS.items() if mask & b]


@dataclass(frozen=True)
class Capabilities:
    known: bool = False
    ag_features: int = 0
    chld: frozenset = field(default_factory=frozenset)

    @classmethod
    def from_handshake(cls, ag_features: Optional[int], chld_modes: Iterable[str] = ()):
        return cls(known=ag_features is not None, ag_features=int(ag_features or 0),
                   chld=frozenset(m.strip() for m in chld_modes if m.strip()))

    @property
    def three_way(self) -> bool:
        return bool(self.ag_features & AG_THREE_WAY)

    @property
    def call_list(self) -> bool:
        return bool(self.ag_features & AG_ENHANCED_CALL_STATUS)

    @property
    def per_call_control(self) -> bool:
        return bool(self.ag_features & AG_ENHANCED_CALL_CONTROL)

    def chld_mode(self, mode: str) -> bool:
        if mode in self.chld:
            return True
        # "1x"/"2x" are listed literally; some phones list "11"/"21" etc.
        if mode in ("1x", "2x"):
            return self.per_call_control and any(m.startswith(mode[0]) and len(m) > 1 for m in self.chld)
        return False

    def matrix(self) -> list[tuple[str, bool]]:
        """For Diagnostics: (feature, supported)."""
        return [
            ("Three-way calling", self.three_way),
            ("Current call list (AT+CLCC)", self.call_list),
            ("Per-call control (AT+CHLD=1x / 2x)", self.per_call_control),
            ("Release held / reject waiting (CHLD=0)", self.chld_mode("0")),
            ("End active, accept other (CHLD=1)", self.chld_mode("1")),
            ("Hold / swap / accept waiting (CHLD=2)", self.chld_mode("2")),
            ("Merge calls (CHLD=3)", self.chld_mode("3")),
            ("Transfer (CHLD=4)", self.chld_mode("4")),
            ("End one call (CHLD=1<n>)", self.chld_mode("1x")),
            ("Private consultation (CHLD=2<n>)", self.chld_mode("2x")),
        ]


@dataclass(frozen=True)
class Operation:
    key: str                  # e.g. "swap", "release:call-3"
    label: str
    command: str              # AT command to send ("" = handled specially)
    enabled: bool = True
    reason: str = ""          # why disabled / what it does
    destructive: bool = False
    confirm: str = ""         # confirmation text, if any
    target: Optional[str] = None


def available_operations(caps: Capabilities, calls: tuple[CallSession, ...]) -> dict[str, Operation]:
    ops: dict[str, Operation] = {}
    if not caps.known or not calls:
        return ops
    S = CallStatus
    active = [c for c in calls if c.status == S.ACTIVE]
    held = [c for c in calls if c.status in (S.HELD, S.RESPONSE_HOLD)]
    waiting = [c for c in calls if c.status == S.WAITING]
    setup = [c for c in calls if c.status.outgoing_setup]
    conference = [c for c in calls if c.multiparty]

    def add(op: Operation):
        ops[op.key] = op

    if waiting:
        w = waiting[0]
        who = w.name or w.number or "the caller"
        if active or held:
            if caps.chld_mode("2"):
                add(Operation("hold_answer", "Hold and answer", "AT+CHLD=2",
                              reason=f"Puts the current call on hold and answers {who}"))
            if caps.chld_mode("1") and active:
                add(Operation("end_answer", "End and answer", "AT+CHLD=1", destructive=True,
                              reason=f"Ends the current call and answers {who}"))
            if caps.chld_mode("0"):
                safe = not held
                add(Operation("decline_waiting", "Decline", "AT+CHLD=0", enabled=safe,
                              reason=("Declines the waiting call" if safe else
                                      "Not available while a call is on hold: your phone would "
                                      "also end the held call. Answer or decline on the phone.")))
        return ops            # nothing else while a call is waiting

    if setup:
        return ops            # wait for the new call to connect or fail

    if active and held:
        if caps.chld_mode("2"):
            add(Operation("swap", "Swap", "AT+CHLD=2",
                          reason="Holds the current call and resumes the other"))
        if caps.chld_mode("3"):
            add(Operation("merge", "Merge", "AT+CHLD=3",
                          reason="Joins the calls into a conference"))
        if caps.chld_mode("1"):
            add(Operation("end_active", "End current call", "AT+CHLD=1", destructive=True,
                          reason="Ends the active call and resumes the held one"))
        if caps.chld_mode("0"):
            add(Operation("end_held", "End held call", "AT+CHLD=0", destructive=True,
                          confirm="End the call that is on hold?",
                          reason="Ends the call that is on hold"))
        if caps.chld_mode("4"):
            add(Operation("transfer", "Transfer", "AT+CHLD=4", destructive=True,
                          confirm="Connect the other two callers to each other and leave the call? "
                                  "You will no longer be on either call.",
                          reason="Connects the other two parties and leaves the call"))
    elif active and caps.chld_mode("2"):
        add(Operation("hold", "Hold", "AT+CHLD=2", reason="Puts the call on hold"))
    elif held and not active and caps.chld_mode("2"):
        add(Operation("resume", "Resume", "AT+CHLD=2", reason="Takes the call off hold"))

    if (active or held) and caps.three_way:
        can_add = not (active and held)
        add(Operation("add_call", "Add caller", "", enabled=can_add,
                      reason="Calls someone else; your phone holds the current call" if can_add
                      else "Merge or end the call on hold first"))

    # Per-call control (only when the phone advertises it)
    if len(conference) > 1 and caps.chld_mode("1x"):
        for c in conference:
            who = c.name or c.number or f"caller {c.hfp_index}"
            add(Operation(f"release:{c.session_id}", f"Remove {who}", f"AT+CHLD=1{c.hfp_index}",
                          destructive=True, confirm=f"Remove {who} from the call?", target=c.session_id))
    if len(conference) > 1 and caps.chld_mode("2x"):
        for c in conference:
            who = c.name or c.number or f"caller {c.hfp_index}"
            add(Operation(f"private:{c.session_id}", f"Talk privately with {who}",
                          f"AT+CHLD=2{c.hfp_index}", target=c.session_id,
                          reason="Holds the others while you talk with this caller"))
    return ops
