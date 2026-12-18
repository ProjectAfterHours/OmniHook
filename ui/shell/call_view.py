"""Active / incoming call surface shown inside the main window.

Header (who, status, duration, voice quality) + keypad + shared CallControls.
A side panel for intelligence features (Smart IVR, captions, Hold for Me…)
appears only when the intelligence engine registers an available panel.
"""
from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QTabWidget, QVBoxLayout, QWidget

from core import intelligence
from core.services import history, people
from core.state import CallPhase
from ui.shell.components.call_controls import CallControls
from ui.shell.components.controls import AudioSelector
from ui.shell.context import ShellContext
from ui.shell.keypad import Keypad
from ui.shell.widgets import Avatar, label, palette


def codec_label(link: dict, codec: int) -> str:
    if link and link.get("running"):
        rate = link.get("sample_rate", 0)
        name = link.get("codec", "")
        hd = "HD voice · " if rate >= 16000 else ""
        return f"{hd}{name} {rate // 1000} kHz"
    return {2: "HD voice · mSBC", 1: "CVSD"}.get(codec, "")


class IntelPanelHost(QFrame):
    """Tabs for registered in-call intelligence panels; hidden when there are none."""

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.setObjectName("IntelPanel")
        self.setMinimumWidth(300)
        self.setMaximumWidth(420)
        v = QVBoxLayout(self)
        v.setContentsMargins(12, 16, 12, 12)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        v.addWidget(self.tabs)
        self._keys: list[str] = []
        intelligence.registry.changed.connect(self.rebuild)
        self.rebuild()

    def rebuild(self):
        panels = intelligence.registry.call_panels()
        keys = [p.key for p in panels]
        if keys != self._keys:
            self._keys = keys
            while self.tabs.count():
                w = self.tabs.widget(0)
                self.tabs.removeTab(0)
                w.deleteLater()
            for p in panels:
                try:
                    self.tabs.addTab(p.factory(self.ctx), p.title)
                except Exception:
                    pass
        self.setVisible(self.tabs.count() > 0)


class CallView(QWidget):
    def __init__(self, ctx: ShellContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.setObjectName("CallView")
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        main = QWidget()
        outer.addWidget(main, 1)
        self.intel = IntelPanelHost(ctx)
        outer.addWidget(self.intel)

        v = QVBoxLayout(main)
        v.setContentsMargins(32, 24, 32, 28)
        v.setSpacing(0)
        self._status = label("", "muted")
        self._status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(self._status)
        v.addStretch(2)

        self._avatar = Avatar(112)
        v.addWidget(self._avatar, 0, Qt.AlignmentFlag.AlignHCenter)
        v.addSpacing(16)
        self._name = label("", "display")
        self._name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._name.setWordWrap(True)
        v.addWidget(self._name)
        v.addSpacing(4)
        self._number = label("", "muted")
        self._number.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(self._number)
        v.addSpacing(10)
        self._timer_lbl = label("", "title")
        self._timer_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(self._timer_lbl)
        v.addSpacing(6)
        self._codec = label("", "chip")
        v.addWidget(self._codec, 0, Qt.AlignmentFlag.AlignHCenter)
        # Start the phone menu assistant for this call (when it isn't set to
        # start on every call); the menu then appears in the side panel.
        self.read_menu = QPushButton("Read phone menu")
        self.read_menu.setProperty("kind", "chip")
        self.read_menu.setCursor(Qt.CursorShape.PointingHandCursor)
        self.read_menu.setToolTip("Listen to this call's phone menu and show its options as "
                                  "buttons. Works offline; nothing is recorded.")
        self.read_menu.clicked.connect(self._read_menu)
        v.addSpacing(8)
        v.addWidget(self.read_menu, 0, Qt.AlignmentFlag.AlignHCenter)
        eng = getattr(ctx, "intelligence", None)
        if eng is not None:
            eng.session_changed.connect(self._update_read_menu)
            eng.status_changed.connect(self._update_read_menu)
        from ui.shell.components.multicall import MultiCallPanel
        self.calls_panel = MultiCallPanel(ctx)
        self.calls_panel.setMaximumWidth(460)
        v.addSpacing(10)
        v.addWidget(self.calls_panel, 0, Qt.AlignmentFlag.AlignHCenter)
        v.addStretch(1)

        self._dtmf = label("", "heading")
        self._dtmf.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._dtmf.setFixedHeight(34)
        self.keypad = Keypad(56, allow_plus=False)
        self.keypad.digit.connect(self.send_digit)
        self._keypad_box = QWidget()
        kb = QVBoxLayout(self._keypad_box)
        kb.setContentsMargins(0, 0, 0, 12)
        kb.setSpacing(10)
        kb.addWidget(self._dtmf)
        kb.addWidget(self.keypad, 0, Qt.AlignmentFlag.AlignHCenter)
        self._keypad_box.setVisible(False)
        v.addWidget(self._keypad_box)

        self.controls = CallControls(ctx)
        self.controls.keypad_toggled.connect(self._toggle_keypad)
        v.addWidget(self.controls)
        v.addSpacing(18)
        self.audio_row = AudioSelector(ctx)
        v.addWidget(self.audio_row)
        v.addStretch(1)

        # Names kept for the window and tests
        self.mute, self.keys = self.controls.mute, self.controls.keys
        self._end, self._answer, self._decline = (self.controls.end, self.controls.answer,
                                                  self.controls.decline)
        self._answer_box, self._decline_box = self.controls.answer_box, self.controls.decline_box

        self._tick = QTimer(self, interval=500)
        self._tick.timeout.connect(self._update_timer)
        ctx.state.changed.connect(self._on_state)
        self._on_state("call")

    def retheme(self, p):
        pass

    def _on_state(self, name: str):
        st = self.ctx.state
        if name == "calls":
            self._layout_for_calls()
            self._on_state("call")
            return
        if name == "call":
            c = st.call
            contact = self.ctx.contacts.get(c.contact_id) if c.contact_id else None
            shown_name = c.name or self.ctx.fmt(c.number) or "Unknown caller"
            self._avatar.set(c.name, people.photo_for(contact),
                             (contact.phone_uid if contact else "") or shown_name)
            self._name.setText(shown_name)
            self._number.setText(self.ctx.fmt(c.number) if c.name else "")
            self._number.setVisible(bool(c.name))
            self.audio_row.setVisible(c.phase != CallPhase.INCOMING)
            self._status.setText("On hold" if c.held else {
                CallPhase.INCOMING: "Incoming call", CallPhase.DIALING: "Calling…",
                CallPhase.ACTIVE: "On call"}.get(c.phase, "Call ended"))
            self._dtmf.setText(c.dtmf)
            self._conference_title()
            if c.phase == CallPhase.IDLE:
                self._tick.stop()
            else:
                self._tick.start()
            self._update_timer()
            self._update_codec()
        elif name in ("audio_link", "codec"):
            self._update_codec()
        if name in ("call", "calls"):
            self._update_read_menu()

    def _update_read_menu(self):
        if not hasattr(self, "read_menu"):
            return
        eng = getattr(self.ctx, "intelligence", None)
        show = eng is not None and eng.can_read_menu_now() and len(self.ctx.state.calls) <= 1
        self.read_menu.setVisible(bool(show))
        if show:
            from ui.design import icons
            from ui.shell.widgets import palette
            self.read_menu.setIcon(icons.icon("keypad", palette().accent, 16))

    def _read_menu(self):
        eng = getattr(self.ctx, "intelligence", None)
        if eng is not None:
            eng.read_menu_now()
        self._update_read_menu()

    def _update_timer(self):
        c = self.ctx.state.call
        self._timer_lbl.setText(history.format_timer(c.duration()) if c.phase == CallPhase.ACTIVE else "")

    def _update_codec(self):
        st = self.ctx.state
        text = codec_label(st.audio_link, st.codec) if st.call.phase == CallPhase.ACTIVE else ""
        self._codec.setText(text)
        self._codec.setToolTip("Voice codec and sample rate negotiated for this call")
        self._codec.setVisible(bool(text))

    def _toggle_keypad(self, on: bool):
        self._keypad_box.setVisible(on)
        self._layout_for_calls()

    def _conference_title(self):
        conf = [c for c in self.ctx.state.calls if c.multiparty]
        if len(conf) < 2:
            return
        names = [c.name or self.ctx.fmt(c.number) or "Unknown caller" for c in conf]
        self._name.setText("Conference call")
        self._number.setText(", ".join(names))
        self._number.setVisible(True)

    def _layout_for_calls(self):
        """With several calls or the keypad open, drop the big avatar to make room."""
        multi = len(self.ctx.state.calls) > 1
        self._avatar.setVisible(not self._keypad_box.isVisibleTo(self) and not multi)
        self.calls_panel.setVisible(multi and not self._keypad_box.isVisibleTo(self))

    def toggle_keypad(self):
        self.controls.toggle_keypad()

    def toggle_mute(self):
        self.controls.toggle_mute()

    def send_digit(self, d: str):
        if self.ctx.state.call.phase in (CallPhase.ACTIVE, CallPhase.DIALING):
            self.ctx.command("dtmf", d)
            self.keypad.flash(d)
            if not self.keys.btn.isChecked():
                self.keys.btn.setChecked(True)
