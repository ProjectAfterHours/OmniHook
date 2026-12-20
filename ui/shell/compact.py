"""Compact window: a small dialer and call controller for multitasking.

Built from the same components as the full window and bound to the same
AppState and commands — no call or device state of its own, so switching
between compact and full never touches the phone or the call audio.
"""
from __future__ import annotations

from PyQt6.QtCore import QByteArray, QSettings, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PyQt6.QtWidgets import QHBoxLayout, QPushButton, QStackedWidget, QVBoxLayout, QWidget

from core.services import history, people
from core.state import CallPhase
from ui.shell.components.call_controls import CallControls
from ui.shell.components.controls import (
    AudioSelector, CallButton, ConnectionIndicator, ContactSuggestions,
)
from ui.shell.components.number_entry import NumberEntry
from ui.shell.keypad import Keypad
from ui.shell.pages.dialer import DialController
from ui.shell.widgets import Avatar, IconButton, LabeledSwitch, label

SIZE = (340, 610)          # fits a typed number, one match and the keypad
MAX_WIDTH = 400          # it's a compact window: never stretches (or reopens) wide
MAX_HEIGHT = 680         # taller only opens an empty gap above the keypad


def keep_above_supported() -> bool:
    """Only X11 lets an app keep its own window on top; Wayland compositors decide."""
    return QGuiApplication.platformName() == "xcb"


class CompactWindow(QWidget):
    expand_requested = pyqtSignal()
    closed = pyqtSignal()

    def __init__(self, ctx, parent=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.ctx = ctx
        self.setObjectName("Shell")
        self.setWindowTitle("OmniHook")
        self.setMinimumWidth(300)   # the minimum height comes from the contents
        self.setMaximumSize(MAX_WIDTH, MAX_HEIGHT)
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 12, 16, 16)
        v.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(6)
        self.indicator = ConnectionIndicator(ctx.state)
        self.indicator.clicked.connect(lambda: (self.expand_requested.emit(),
                                                ctx.command("navigate", "device")))
        top.addWidget(self.indicator, 1)
        # "Compact" on; switching it off opens the full window on the Dialer.
        self.expand = LabeledSwitch("Compact", True, "Switch to the full window")
        self.expand.toggled.connect(self._go_full)
        top.addWidget(self.expand)
        v.addLayout(top)

        # New texts (say, a verification link during a support call): one click
        # opens the full window on the conversation, as the banner does.
        self.new_msg = QPushButton()
        self.new_msg.setProperty("kind", "chip")
        self.new_msg.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_msg.setToolTip("Open Messages in the full window. A call keeps going.")
        self.new_msg.clicked.connect(lambda: ctx.command("open_latest_message"))
        self.new_msg.hide()
        v.addWidget(self.new_msg, 0, Qt.AlignmentFlag.AlignHCenter)

        self.stack = QStackedWidget()
        v.addWidget(self.stack, 1)

        # Idle: dialer
        dial = QWidget()
        d = QVBoxLayout(dial)
        d.setContentsMargins(0, 0, 0, 0)
        d.setSpacing(10)
        self.entry = NumberEntry(ctx, compact=True)
        d.addWidget(self.entry)
        self.suggestions = ContactSuggestions(ctx, title=False)
        d.addWidget(self.suggestions)
        d.addStretch(1)
        self.keypad = Keypad(54)
        d.addWidget(self.keypad, 0, Qt.AlignmentFlag.AlignHCenter)
        self.call_btn = CallButton()
        d.addWidget(self.call_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        self.status = label("", "caption")
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        d.addWidget(self.status)
        self.audio = AudioSelector(ctx, compact=True)
        d.addWidget(self.audio)
        self.stack.addWidget(dial)
        self.controller = DialController(ctx, self.entry, self.keypad, self.call_btn,
                                         self.suggestions, self.status)
        self.entry.changed.connect(self._fit_suggestions)

        # On a call
        call = QWidget()
        c = QVBoxLayout(call)
        c.setContentsMargins(0, 4, 0, 0)
        c.setSpacing(6)
        head = QHBoxLayout()
        head.setSpacing(12)
        self.avatar = Avatar(48)
        head.addWidget(self.avatar)
        who = QVBoxLayout()
        who.setSpacing(2)
        self.name = label("", "title")
        self.sub = label("", "muted")
        who.addWidget(self.name)
        who.addWidget(self.sub)
        head.addLayout(who, 1)
        c.addLayout(head)
        self.dtmf = label("", "heading")
        self.dtmf.setAlignment(Qt.AlignmentFlag.AlignCenter)
        c.addWidget(self.dtmf)
        from ui.shell.components.multicall import MultiCallPanel
        self.calls_panel = MultiCallPanel(ctx, compact=True)
        c.addWidget(self.calls_panel)
        c.addStretch(1)
        self.call_keypad = Keypad(50, allow_plus=False)
        self.call_keypad.digit.connect(self.send_digit)
        self.call_keypad.hide()
        c.addWidget(self.call_keypad, 0, Qt.AlignmentFlag.AlignHCenter)
        c.addStretch(1)
        self.controls = CallControls(ctx, compact=True)
        self.controls.keypad_toggled.connect(self._toggle_keypad)
        c.addWidget(self.controls)
        c.addSpacing(6)
        self.call_audio = AudioSelector(ctx, compact=True)
        c.addWidget(self.call_audio)
        self.stack.addWidget(call)
        self._call_page = call

        self._tick = QTimer(self, interval=500)
        self._tick.timeout.connect(self._update_call)
        self._call_keys = []
        for seq, fn in (("M", self.controls.toggle_mute), ("K", self.controls.toggle_keypad),
                        ("H", lambda: ctx.command("hold"))):
            self._call_keys.append(self._shortcut(seq, fn))
        for dch in "0123456789*#":
            self._call_keys.append(self._shortcut(dch, lambda dch=dch: self.send_digit(dch)))
        self._shortcut("Ctrl+E", lambda: ctx.state.in_call and ctx.command("hangup"))
        ctx.state.changed.connect(self._on_state)
        self._on_state("call")
        self._show_unread()
        self.retheme()
        self._restore()
        self._fit_suggestions()
        self.set_keep_above(bool(getattr(ctx.cfg.ui, "compact_on_top", False)))
        self._shortcut("Ctrl+Shift+V",
                       lambda: not self.ctx.state.in_call and self.entry.start_voice())

    def _shortcut(self, seq, fn):
        s = QShortcut(QKeySequence(seq), self)
        s.activated.connect(fn)
        return s

    # ── window ──
    def _restore(self):
        geo = QSettings("OmniHook", "OmniHook").value("compact/geometry")
        if isinstance(geo, QByteArray) and not geo.isEmpty():
            self.restoreGeometry(geo)
            # saved wide or tall, before there were limits
            self.resize(SIZE[0] if self.width() >= MAX_WIDTH else self.width(),
                        SIZE[1] if self.height() >= MAX_HEIGHT else self.height())
        else:
            self.resize(*SIZE)

    def save_geometry(self):
        QSettings("OmniHook", "OmniHook").setValue("compact/geometry", self.saveGeometry())

    def set_keep_above(self, on: bool):
        if not keep_above_supported():
            return
        visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on)
        if visible:
            self.show()

    def _go_full(self, on: bool):
        if not on:
            self.expand.set_checked_quietly(True)            # on again for next time
            self.expand_requested.emit()
            if not self.ctx.state.in_call:
                self.ctx.command("navigate", "dialer")

    def closeEvent(self, e):
        self.save_geometry()
        e.accept()
        self.closed.emit()

    def hideEvent(self, e):
        self.save_geometry()
        super().hideEvent(e)

    def showEvent(self, e):
        super().showEvent(e)
        if not self.ctx.state.in_call:
            QTimer.singleShot(0, self.entry.focus)

    # ── content ──
    def _fit_suggestions(self, *_):
        has = bool(self.entry.raw()) and bool(self.suggestions.items)
        name = has and self.entry.is_name_query()
        # Make room before the match appears, so the window never has to grow:
        # smaller keys while a match shows, and one match with the keypad.
        if not has:
            self.suggestions.hide()          # (hide matches before the keypad returns)
        self.keypad.set_key_size(46 if has else 54)
        self.keypad.setVisible(not name)
        self.suggestions.setFixedHeight(self.suggestions.preferred_height(2 if name else 1))
        self.suggestions.setVisible(has)

    def _show_unread(self):
        st = self.ctx.state
        n = int(getattr(st, "unread_messages", 0) or 0)
        self.new_msg.setText(("New message" if n == 1 else f"{n} new messages") + "  ·  Open")
        self.new_msg.setVisible(n > 0)

    def retheme(self, p=None):
        from ui.design import icons
        from ui.shell.widgets import palette
        self.new_msg.setIcon(icons.icon("message", (p or palette()).accent, 14))

    def _on_state(self, name):
        if name in ("unread_messages", "messages_on"):
            self._show_unread()
            return
        if name == "calls":
            name = "call"                      # conference title may change
        if name != "call":
            return
        c = self.ctx.state.call
        on_call = c.phase != CallPhase.IDLE
        self.stack.setCurrentIndex(1 if on_call else 0)
        for s in self._call_keys:
            s.setEnabled(on_call)
        if on_call:
            contact = self.ctx.contacts.get(c.contact_id) if c.contact_id else None
            shown = c.name or self.ctx.fmt(c.number) or "Unknown caller"
            self.avatar.set(c.name, people.photo_for(contact),
                            (contact.phone_uid if contact else "") or shown)
            conf = sum(1 for x in self.ctx.state.calls if x.multiparty) > 1
            self.name.setText("Conference call" if conf else shown)
            self.dtmf.setText(c.dtmf)
            self._tick.start()
        else:
            self._tick.stop()
            self.call_keypad.hide()
        self._update_call()

    def _update_call(self):
        c = self.ctx.state.call
        if c.phase == CallPhase.ACTIVE:
            state = "On hold" if c.held else "On call"
            text = f"{state} · {history.format_timer(c.duration())}"
        else:
            text = {CallPhase.INCOMING: "Incoming call", CallPhase.DIALING: "Calling…"}.get(c.phase, "")
        number = self.ctx.fmt(c.number) if c.name else ""
        if sum(1 for x in self.ctx.state.calls if x.multiparty) > 1:
            number = ""
        self.sub.setText(" · ".join(x for x in (text, number) if x))

    def _toggle_keypad(self, on: bool):
        self.call_keypad.setVisible(on)
        self.calls_panel.setVisible(not on and len(self.ctx.state.calls) > 1)

    def send_digit(self, d: str):
        if self.ctx.state.call.phase in (CallPhase.ACTIVE, CallPhase.DIALING):
            self.ctx.command("dtmf", d)
            self.call_keypad.flash(d)
            if not self.controls.keys.btn.isChecked():
                self.controls.keys.btn.setChecked(True)
