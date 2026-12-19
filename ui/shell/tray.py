"""Tray icon for the new interface: symbolic glyph, state dot, missed badge."""
from __future__ import annotations

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap

from core.state import CallPhase, Connection
from ui.design import icons
from ui.tray import TrayIcon

# Red: calls won't ring here (on a call, or GNOME Do Not Disturb is on).
_DOT = {"connected": "#2ec27e", "call": "#e5485d", "dnd": "#e5485d", "off": None}


def tray_pixmap(state: str, missed: int = 0, muted: bool = False, size: int = 64) -> QPixmap:
    px = QPixmap(size, size)
    px.fill(Qt.GlobalColor.transparent)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    glyph = icons.pixmap("phone-filled" if state != "off" else "phone", "#ffffff", size, 1.0)
    p.setOpacity(1.0 if state != "off" else 0.75)
    p.drawPixmap(0, 0, glyph)
    p.setOpacity(1.0)
    dot = _DOT.get(state)
    if missed:
        r = size * 0.46
        p.setBrush(QColor("#e5485d"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QRectF(size - r, 0, r, r))
        f = QFont()
        f.setPixelSize(int(r * 0.7))
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#ffffff"))
        p.drawText(QRectF(size - r, 0, r, r), Qt.AlignmentFlag.AlignCenter, str(min(missed, 9)))
    elif dot:
        r = size * 0.32
        p.setBrush(QColor(dot))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QRectF(size - r - 1, size - r - 1, r, r))
    if muted:
        pen = p.pen()
        p.setPen(QColor("#ffffff"))
        p.drawLine(int(size * 0.1), int(size * 0.1), int(size * 0.9), int(size * 0.9))
        p.setPen(pen)
    p.end()
    return px


class ShellTray(TrayIcon):
    """Tray for the new interface. Every action is enabled only when it applies
    to the current state; nothing destructive acts on an unclear target."""

    def __init__(self, parent=None):
        self._state = None
        self._win = None
        super().__init__(parent)
        self._tray.setToolTip("HandsFree")
        from core.services.dnd import DndWatcher
        self._dnd = DndWatcher(self)
        self._dnd.changed.connect(lambda _on: self._sync())
        self._refresh_icon()

    def dnd_on(self) -> bool:
        dnd = getattr(self, "_dnd", None)
        return bool(dnd and dnd.on)

    def bind_state(self, state):
        self._state = state
        state.changed.connect(lambda name: name in ("call", "connection", "missed_calls",
                                                    "unread_messages", "messages_on",
                                                    "device_name", "phone", "last_dialled",
                                                    "devices", "muted", "calls", "call_ops",
                                                    "pending_op")
                              and self._sync())
        self._sync()

    def bind_shell(self, window):
        """Route window-level actions (compact, redial, decline, reconnect) to the shell."""
        self._win = window
        self._act_compact.triggered.connect(lambda: window.command("compact"))
        self._act_voice.triggered.connect(window.voice_dial_from_tray)
        self._act_messages.triggered.connect(lambda: (window.show_full(),
                                                      window.navigate("messages")))
        from core.intelligence import registry
        registry.changed.connect(self._update_menu_state)
        self._act_redial.triggered.connect(lambda: window.command("redial"))
        self._act_decline.triggered.connect(lambda: window.command("decline"))
        self._act_reconnect.triggered.connect(lambda: window.command("reconnect"))
        self._act_status.triggered.connect(lambda: (window.show_full(), window.navigate("device")))
        self._act_open_call.triggered.connect(lambda: window.present_call(force=True))
        self._act_mute_mic.triggered.connect(lambda: window.command("mute", not self._state.muted))
        self._act_show.triggered.disconnect()
        self._act_show.triggered.connect(window.open_home)
        self._sync()

    def _sync(self):
        if self._state is None:
            return
        # The badge counts missed calls and unread messages together.
        self._missed_calls = self._state.missed_calls + getattr(self._state, "unread_messages", 0)
        self._update_menu_state()
        self._refresh_icon()

    def _build_menu(self):
        from PyQt6.QtWidgets import QMenu
        menu = QMenu()
        self._act_status = menu.addAction("Not connected")
        self._act_status.setToolTip("Show phone details")
        menu.addSeparator()
        self._act_show = menu.addAction("Open HandsFree")
        self._act_show.triggered.connect(self.action_show_window)
        self._act_compact = menu.addAction("Open compact dialer")
        self._act_voice = menu.addAction("Dial by voice")
        self._act_voice.setToolTip("Say a name or number; you confirm before it calls")
        self._act_voice.setVisible(False)
        self._act_messages = menu.addAction("Open Messages")
        self._act_messages.setToolTip("Google Messages in HandsFree")
        self._act_messages.setVisible(False)          # only once Messages is set up
        menu.addSeparator()
        # calls
        self._act_answer = menu.addAction("Answer")
        self._act_answer.triggered.connect(self.action_answer)
        self._act_decline = menu.addAction("Decline")
        self._act_open_call = menu.addAction("Show call")
        self._act_mute_mic = menu.addAction("Mute microphone")
        # Multi-call (shown only when the phone reports the operation)
        self._call_ops: dict = {}
        for key, text in (("hold_answer", "Hold and answer"), ("end_answer", "End and answer"),
                          ("decline_waiting", "Decline waiting call"), ("swap", "Swap calls"),
                          ("merge", "Merge calls"), ("end_held", "End held call")):
            a = menu.addAction(text)
            a.setVisible(False)
            a.triggered.connect(lambda _=False, k=key: self._run_call_op(k))
            self._call_ops[key] = a
        self._act_hangup = menu.addAction("End call")
        self._act_hangup.triggered.connect(self.action_hangup)
        self._act_redial = menu.addAction("Redial")
        menu.addSeparator()
        # phone
        self._act_reconnect = menu.addAction("Reconnect phone")
        self._act_connect = self._act_reconnect          # base class bookkeeping
        self._act_disconnect = menu.addAction("Disconnect")
        self._act_disconnect.triggered.connect(self.action_disconnect)
        self._act_sync = menu.addAction("Sync contacts")
        self._act_sync.triggered.connect(self.action_sync_contacts)
        menu.addSeparator()
        self._act_unmute = menu.addAction("Ring again for incoming calls")
        self._act_unmute.triggered.connect(self._unmute)
        self._act_unmute.setVisible(False)
        self._act_mute_toggle = menu.addAction("Silence incoming calls")
        sub = QMenu("Silence incoming calls", menu)
        for text, minutes in (("15 minutes", 15), ("30 minutes", 30), ("1 hour", 60),
                              ("2 hours", 120), ("4 hours", 240)):
            sub.addAction(text).triggered.connect(lambda _=False, m=minutes: self._mute_for(m))
        sub.addSeparator()
        sub.addAction("Until I turn it back on").triggered.connect(self._mute_indefinitely)
        self._act_mute_toggle.setMenu(sub)
        menu.addSeparator()
        menu.addAction("Quit HandsFree").triggered.connect(self.action_quit)
        return menu

    def _update_menu_state(self):
        st = self._state
        if st is None or not hasattr(self, "_act_redial"):
            return
        from core.state import Connection
        from ui.shell.components.controls import status_summary
        _role, text, tip = status_summary(st)
        if st.connected and st.phone.battery is not None:
            text = f"{text} · battery {st.phone.battery_percent}%"
        self._act_status.setText(text if st.connected else f"Phone: {text}")
        if self.dnd_on() and st.connected and not st.in_call:
            text = f"{text} · Do Not Disturb"
            tip = f"{tip}. Do Not Disturb is on: calls won't ring"
            self._act_status.setText(text)
        unread = getattr(st, "unread_messages", 0)
        if unread:
            tip = f"{tip}. {unread} unread message{'s' if unread != 1 else ''}"
        self._tray.setToolTip(f"HandsFree — {tip}")
        self._act_messages.setVisible(bool(getattr(st, "messages_on", False)))
        self._act_messages.setText(f"Open Messages ({unread} unread)" if unread else "Open Messages")
        ringing = st.call.phase == CallPhase.INCOMING
        active = st.in_call and not ringing
        who = st.call.name or st.call.number
        self._act_answer.setVisible(ringing)
        self._act_decline.setVisible(ringing)
        self._act_answer.setText(f"Answer {who}" if who else "Answer")
        from core.intelligence import registry
        self._act_voice.setVisible(registry.voice_provider() is not None and self._win is not None)
        self._act_voice.setEnabled(st.connected and not st.in_call)
        self._act_hangup.setVisible(active)
        self._act_hangup.setText(f"End call with {who}" if who else "End call")
        self._act_open_call.setVisible(active)
        self._act_mute_mic.setVisible(active)
        self._act_mute_mic.setText("Unmute microphone" if st.muted else "Mute microphone")
        number = self._win.redial_number() if self._win else st.last_dialled
        self._act_redial.setText(f"Redial {number}" if number else "Redial")
        self._act_redial.setEnabled(bool(number) and st.connected and not st.in_call)
        self._act_reconnect.setText("Reconnect phone" if st.connected else "Connect phone")
        self._act_reconnect.setEnabled(bool(st.devices) and not st.in_call
                                       and st.connection not in (Connection.CONNECTING, Connection.BT_OFF))
        self._act_disconnect.setEnabled(st.connected and not st.in_call)
        self._act_sync.setEnabled(st.connected and not st.sync.running)
        ops = st.call_ops
        waiting = next((c for c in st.calls if c.status.name == "WAITING"), None)
        for key, act in self._call_ops.items():
            op = ops.get(key)
            act.setVisible(op is not None)
            if op is None:
                continue
            act.setEnabled(op.enabled and not st.pending_op)
            act.setToolTip(op.reason)
            if waiting is not None and key in ("hold_answer", "end_answer", "decline_waiting"):
                w = waiting.name or waiting.number or "caller"
                act.setText({"hold_answer": f"Hold and answer {w}", "end_answer": f"End call and answer {w}",
                             "decline_waiting": f"Decline {w}"}[key])
            else:
                act.setText(op.label if key != "merge" else "Merge calls")
        if len(st.calls) > 1:
            self._act_hangup.setText("End current call")

    def _run_call_op(self, key: str):
        st = self._state
        op = st.call_ops.get(key) if st is not None else None
        if op is None or self._win is None:
            return
        if op.confirm:
            from ui.shell.components.multicall import run_op
            run_op(self._win.ctx, op, None)
        else:
            self._win.command("call_op", key)

    def _refresh_icon(self):
        if not hasattr(self, "_tray"):
            return
        st = self._state
        if st is not None:
            state = "call" if st.in_call else ("connected" if st.connected else "off")
            if state == "connected" and self.dnd_on():
                state = "dnd"
        elif getattr(self, "_in_call", False):
            state = "call"
        elif getattr(self, "_connected_device", None):
            state = "connected"
        else:
            state = "off"
        self._tray.setIcon(QIcon(tray_pixmap(state, getattr(self, "_missed_calls", 0),
                                             getattr(self, "_muted", False))))
