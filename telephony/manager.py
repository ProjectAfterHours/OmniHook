"""CallManager: the one place multi-call state and operations live.

- After any call event (CIEV call/callsetup/callheld, +CCWA, +CLIP, an
  operation finishing) it asks the phone for AT+CLCC (debounced, one query in
  flight at a time) and reconciles the registry from the complete reply.
- Operations are validated against the current capabilities and calls, sent
  one at a time, shown as pending until the phone answers, then re-queried.
  The UI is never changed optimistically.
- Publishes to AppState: calls, call_ops, pending_op, call_error,
  capabilities — and keeps the single-call `call` field in step for the
  existing single-call views.

Runs on the Qt main thread. HFP callbacks arrive on the SLC thread and are
forwarded through queued signals.
"""
from __future__ import annotations

import logging
import time
from dataclasses import replace
from typing import Callable, Optional

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from telephony.capabilities import Capabilities, Operation, available_operations
from telephony.model import CallStatus, parse_clcc_lines
from telephony.registry import CallRegistry

logger = logging.getLogger(__name__)

REFRESH_DEBOUNCE_MS = 250
OP_TIMEOUT_MS = 6000
EMPTY_RETRY_MS = 500


class CallManager(QObject):
    _clcc_reply = pyqtSignal(bool, list)        # from the SLC thread
    _op_reply = pyqtSignal(int, bool)

    def __init__(self, state, hfp: Callable, identify: Callable, dial: Callable,
                 parent=None):
        """hfp() -> (HfpProfileManager | None, device_path); identify(number) ->
        (name, contact_id); dial(number) places an additional call."""
        super().__init__(parent)
        self.state = state
        self._hfp = hfp
        self._dial = dial
        self.registry = CallRegistry(identify)
        self.caps = Capabilities()
        self._querying = False
        self._dirty = False
        self._empty_retries = 0
        self._synced_once = False
        self._op_token = 0
        self._last_raw: list[str] = []
        self._debounce = QTimer(self, singleShot=True, interval=REFRESH_DEBOUNCE_MS)
        self._debounce.timeout.connect(self._query)
        self._op_timer = QTimer(self, singleShot=True, interval=OP_TIMEOUT_MS)
        self._op_timer.timeout.connect(self._op_timeout)
        self._clcc_reply.connect(self._on_clcc)
        self._op_reply.connect(self._on_op_reply)

    # ── capability discovery ─────────────────────────────────────────────────
    def set_capabilities(self, caps: Capabilities):
        self.caps = caps
        self.state.set("capabilities", caps)
        logger.info("Phone call features: %s", ", ".join(
            f"{k}={'yes' if v else 'no'}" for k, v in caps.matrix()))
        self._publish()

    # ── events ───────────────────────────────────────────────────────────────
    def on_event(self, kind: str, data: dict):
        """Call-related HFP event: refresh the call list soon."""
        if kind == "ciev" and data.get("name") == "call" and data.get("value") == 0:
            # No calls at all: the phone says so directly.
            self._apply([], complete=True)
            return
        self.refresh()

    def refresh(self):
        if self.caps.call_list:
            self._debounce.start()

    def on_connected(self):
        """(Re)connected: rebuild the call list from the phone, never from memory."""
        self.registry.clear()
        self._synced_once = False
        self._publish()
        self.refresh()

    def on_disconnected(self):
        self._op_timer.stop()
        self._querying = False
        self.registry.clear()
        self.caps = Capabilities()
        for name, value in (("calls", ()), ("call_ops", {}), ("pending_op", ""),
                            ("capabilities", Capabilities())):
            self.state.set(name, value)

    # ── AT+CLCC ──────────────────────────────────────────────────────────────
    def _query(self):
        if self._querying:
            self._dirty = True
            return
        hfp, path = self._hfp()
        if hfp is None or not path:
            return
        self._querying = True
        self._dirty = False
        ok = hfp.query_calls(lambda ok, lines: self._clcc_reply.emit(bool(ok), list(lines)), path)
        if not ok:
            self._querying = False

    def _on_clcc(self, ok: bool, lines: list):
        self._querying = False
        if not ok:
            logger.debug("AT+CLCC failed; keeping the current call list")
        else:
            self._last_raw = lines
            logger.debug("CLCC: %s", lines or "(no calls)")
            entries = parse_clcc_lines(lines)
            if entries is None:
                logger.warning("Ignoring malformed call list: %s", lines)
            elif not entries and self.state.in_call and self._empty_retries < 2:
                # The phone may be mid-transition; don't drop calls on one empty reply.
                self._empty_retries += 1
                QTimer.singleShot(EMPTY_RETRY_MS, self._query)
            else:
                self._empty_retries = 0
                self._apply(entries, complete=True)
        if self._dirty:
            self._debounce.start()

    def _apply(self, entries, complete: bool):
        first = not self._synced_once
        added, changed, ended = self.registry.reconcile(entries, time.monotonic(), first_sync=first)
        self._synced_once = True
        if added or ended:
            logger.info("Calls: %s", ", ".join(
                f"{c.hfp_index}:{c.status.label}{' (conf)' if c.multiparty else ''}"
                for c in self.registry.calls) or "none")
        self._publish()

    # ── publishing ───────────────────────────────────────────────────────────
    def _publish(self):
        calls = self.registry.calls
        self.state.set("calls", calls)
        self.state.set("call_ops", available_operations(self.caps, calls))
        self._sync_focus(calls)

    def _sync_focus(self, calls):
        """Keep the single-call view (state.call) on the call you're talking on."""
        st = self.state
        if not calls or not st.in_call:
            return
        focus = next((c for c in calls if c.status == CallStatus.ACTIVE), None) \
            or next((c for c in calls if c.status in (CallStatus.HELD, CallStatus.RESPONSE_HOLD)), None)
        if focus is None:
            return
        cur = st.call
        held = focus.status != CallStatus.ACTIVE
        changes = {"held": held}
        if focus.number and focus.number != cur.number:
            changes.update(number=focus.number, name=focus.name, contact_id=focus.contact_id,
                           dtmf="", extension="")
            if focus.connected_at is not None:
                changes["started_at"] = focus.connected_at
        st.set("call", replace(cur, **changes))

    # ── operations ───────────────────────────────────────────────────────────
    def operation(self, key: str) -> Optional[Operation]:
        return available_operations(self.caps, self.registry.calls).get(key)

    def execute(self, key: str) -> bool:
        """Run an available, enabled operation. Returns False if refused."""
        if self.state.pending_op:
            logger.info("Call operation %s ignored: %s still pending", key, self.state.pending_op)
            return False
        op = self.operation(key)
        if op is None or not op.enabled:
            logger.info("Call operation %s not available now", key)
            self.state.set("call_error", f"{op.label if op else key} isn't available right now")
            return False
        if op.target and self.registry.get(op.target) is None:
            self.state.set("call_error", "That call has ended")
            return False
        if key == "add_call":
            return False                       # use add_call(number)
        hfp, path = self._hfp()
        if hfp is None:
            return False
        self._op_token += 1
        token = self._op_token
        self.state.set("call_error", "")
        self.state.set("pending_op", key)
        logger.info("Call operation: %s (%s)", op.label, op.command)
        mode = op.command.split("=", 1)[1] if op.command.startswith("AT+CHLD=") else None
        cb = lambda ok, _lines, t=token: self._op_reply.emit(t, bool(ok))
        sent = hfp.chld(mode, cb, path) if mode is not None else hfp.send_tracked(op.command, cb, path)
        if not sent:
            self.state.set("pending_op", "")
            return False
        self._op_timer.start()
        return True

    def add_call(self, number: str) -> bool:
        op = self.operation("add_call")
        if op is None or not op.enabled or self.state.pending_op:
            self.state.set("call_error", op.reason if op else "Adding a caller isn't available now")
            return False
        if not number:
            return False
        self.state.set("call_error", "")
        # The phone holds the current call itself when the new one is placed.
        self._dial(number)
        self.refresh()
        return True

    def _on_op_reply(self, token: int, ok: bool):
        if token != self._op_token or not self.state.pending_op:
            return                             # late reply after a timeout
        self._op_timer.stop()
        key = self.state.pending_op
        self.state.set("pending_op", "")
        if not ok:
            logger.warning("Phone rejected call operation %s", key)
            self.state.set("call_error", "Your phone or carrier didn't allow that")
        self.refresh()

    def _op_timeout(self):
        key = self.state.pending_op
        if key:
            logger.warning("No reply to call operation %s", key)
            self.state.set("pending_op", "")
            self.state.set("call_error", "No response from your phone")
            self._op_token += 1
            self.refresh()

    # ── diagnostics ──
    def last_call_list(self) -> list[str]:
        return list(self._last_raw)
