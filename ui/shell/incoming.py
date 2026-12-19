"""
Incoming-call presentation for the new interface.

Constructed by the controller exactly like the classic popup
(number=, contact=, timeout_seconds=) with `answered` / `rejected` signals.
Shows the call screen in the main window and a GNOME notification with
Answer / Decline buttons (works even when the window is behind others —
Wayland does not let apps raise or pin their own windows).
"""
from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from core import dialing

_host: list = [None]          # the ShellWindow (set at startup)


def set_host(window) -> None:
    _host[0] = window


class IncomingCallWindow(QObject):
    answered = pyqtSignal()
    rejected = pyqtSignal()
    silenced = pyqtSignal()

    def __init__(self, number: str = "", contact=None, timeout_seconds: int = 30, parent=None):
        super().__init__(parent)
        self.number = number
        self.contact = contact
        self.name = ""                 # caller name sent by the phone, if no local contact
        self._nid = 0
        self._done = False
        self.quiet = False             # Do Not Disturb: no pop-up window or banner
        self._timeout = QTimer(self, singleShot=True, interval=max(5, timeout_seconds) * 1000)
        self._timeout.timeout.connect(self._expire)
        host = _host[0]
        self._notifier = getattr(host, "notifier", None)
        if self._notifier:
            self._notifier.action.connect(self._on_action)

    def _caller(self) -> str:
        host = _host[0]
        region = host.ctx.state.region if host else ""
        if self.contact and self.contact.effective_name:
            return self.contact.effective_name
        if self.name:
            return self.name
        return dialing.format_for_display(self.number, region) or "Unknown caller"

    def show(self):
        host = _host[0]
        if host:
            host.present_call(quiet=self.quiet)
        if self._notifier and self._notifier.available:
            self._post()
        self._timeout.start()

    def _post(self):
        host = _host[0]
        sub = ""
        if (self.contact or self.name) and self.number:
            region = host.ctx.state.region if host else ""
            sub = dialing.format_for_display(self.number, region)
        device = host.ctx.state.device_name if host else ""
        body = " · ".join(x for x in (sub, f"via {device}" if device else "") if x)
        self._nid = self._notifier.notify(
            f"Incoming call — {self._caller()}", body,
            actions=[("decline", "Decline"), ("answer", "Answer")],
            # Critical shows even in Do Not Disturb; normal goes quietly to the list.
            urgency=1 if self.quiet else 2, resident=True, replaces=self._nid,
            category="call.incoming")

    def update_caller(self, name: str = ""):
        """Caller details arrived later (repeat RING / caller ID): update the
        notification in place (same id), without closing it."""
        if self._done:
            return
        self.name = name or self.name
        if self._notifier and self._notifier.available and self._nid:
            self._post()
        host = _host[0]
        if host is not None and hasattr(host, "call_view"):
            pass                       # the call screen follows AppState already

    def _on_action(self, nid: int, key: str):
        if nid != self._nid or self._done:
            return
        if key == "answer":
            self._finish()
            self.answered.emit()
        elif key == "decline":
            self._finish()
            self.rejected.emit()
        elif key == "default":
            host = _host[0]
            if host:
                host.present_call(force=True)

    def _expire(self):
        # Stop showing the prompt; the phone decides when ringing ends.
        self._close_notification()

    def _finish(self):
        self._done = True
        self._timeout.stop()
        self._close_notification()

    def _close_notification(self):
        if self._notifier and self._nid:
            self._notifier.close(self._nid)
            self._nid = 0

    def close(self):
        self._finish()
        if self._notifier:
            try:
                self._notifier.action.disconnect(self._on_action)
            except TypeError:
                pass
        return True
