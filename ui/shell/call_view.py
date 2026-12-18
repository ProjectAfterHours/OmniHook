"""Active / incoming call surface shown inside the main window."""
from __future__ import annotations

from PyQt6.QtCore import QPoint, QSize, Qt, QTimer
from PyQt6.QtWidgets import (
    QHBoxLayout, QLabel, QMenu, QPushButton, QSlider, QVBoxLayout, QWidget, QWidgetAction,
)

from core.services import audio_devices as ad
from core.services import history, people
from core.state import CallPhase
from ui.design import icons
from ui.shell.context import ShellContext
from ui.shell.keypad import Keypad
from ui.shell.widgets import Avatar, label, palette, polish


def codec_label(link: dict, codec: int) -> str:
    if link and link.get("running"):
        rate = link.get("sample_rate", 0)
        name = link.get("codec", "")
        hd = "HD voice · " if rate >= 16000 else ""
        return f"{hd}{name} {rate // 1000} kHz"
    return {2: "HD voice · mSBC", 1: "CVSD"}.get(codec, "")


class _RoundAction(QWidget):
    """Round button with a caption below (Mute, Keypad, Audio)."""

    def __init__(self, icon_name: str, text: str, checkable: bool = False,
                 checked_icon: str | None = None, parent=None):
        super().__init__(parent)
        self.icon_name, self.checked_icon = icon_name, checked_icon or icon_name
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)
        self.btn = QPushButton()
        self.btn.setProperty("kind", "toggle")
        self.btn.setCheckable(checkable)
        self.btn.setIconSize(QSize(24, 24))
        self.btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn.setAccessibleName(text)
        self.btn.toggled.connect(lambda _: self.retheme(palette()))
        v.addWidget(self.btn, 0, Qt.AlignmentFlag.AlignHCenter)
        self.caption = label(text, "caption")
        self.caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(self.caption)
        self.retheme(palette())

    def retheme(self, p):
        on = self.btn.isCheckable() and self.btn.isChecked()
        self.btn.setIcon(icons.icon(self.checked_icon if on else self.icon_name,
                                    p.window if on else p.text, 24))


class CallView(QWidget):
    def __init__(self, ctx: ShellContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.setObjectName("CallView")
        v = QVBoxLayout(self)
        v.setContentsMargins(32, 28, 32, 32)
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
        v.addStretch(1)

        # keypad (hidden until toggled)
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

        # in-call actions
        self._actions = QWidget()
        ah = QHBoxLayout(self._actions)
        ah.setContentsMargins(0, 0, 0, 0)
        ah.setSpacing(28)
        ah.addStretch(1)
        self.mute = _RoundAction("mic", "Mute", checkable=True, checked_icon="mic-off")
        self.mute.btn.setToolTip("Mute microphone (M)")
        self.mute.btn.toggled.connect(lambda on: ctx.command("mute", on))
        self.keys = _RoundAction("keypad", "Keypad", checkable=True)
        self.keys.btn.setToolTip("Show keypad (K)")
        self.keys.btn.toggled.connect(self._toggle_keypad)
        self.audio = _RoundAction("speaker", "Audio")
        self.audio.btn.setToolTip("Speaker, microphone and volume")
        self.audio.btn.clicked.connect(self._audio_menu)
        for w in (self.mute, self.keys, self.audio):
            ah.addWidget(w)
        ah.addStretch(1)
        v.addWidget(self._actions)
        v.addSpacing(22)

        # end / answer / decline
        bottom = QHBoxLayout()
        bottom.setSpacing(64)
        bottom.addStretch(1)
        self._decline = self._round("phone-end", "danger", "Decline (Esc)")
        self._decline.clicked.connect(lambda: ctx.command("decline"))
        self._answer = self._round("phone-filled", "success", "Answer (Enter)")
        self._answer.clicked.connect(lambda: ctx.command("answer"))
        self._end = self._round("phone-end", "danger", "End call (Ctrl+E)")
        self._end.clicked.connect(lambda: ctx.command("hangup"))
        self._decline_box = self._captioned(self._decline, "Decline")
        self._answer_box = self._captioned(self._answer, "Answer")
        for b in (self._decline_box, self._end, self._answer_box):
            bottom.addWidget(b)
        bottom.addStretch(1)
        v.addLayout(bottom)
        v.addStretch(1)

        self._tick = QTimer(self, interval=500)
        self._tick.timeout.connect(self._update_timer)
        ctx.state.changed.connect(self._on_state)
        self._on_state("call")

    @staticmethod
    def _captioned(btn: QPushButton, text: str) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        v.addWidget(btn, 0, Qt.AlignmentFlag.AlignHCenter)
        cap = label(text, "caption")
        cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(cap)
        return w

    def _round(self, icon_name: str, tone: str, tip: str) -> QPushButton:
        b = QPushButton()
        b.setProperty("kind", "call")
        b.setProperty("tone", tone)
        b.setToolTip(tip)
        b.setAccessibleName(tip.split(" (")[0])
        b.setIconSize(QSize(26, 26))
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b._icon_name = icon_name
        return b

    def retheme(self, p):
        for b in (self._decline, self._answer, self._end):
            b.setIcon(icons.icon(b._icon_name, p.on_solid, 26))

    # ── state ──
    def _on_state(self, name: str):
        st = self.ctx.state
        if name == "call":
            c = st.call
            contact = self.ctx.contacts.get(c.contact_id) if c.contact_id else None
            shown_name = c.name or self.ctx.fmt(c.number) or "Unknown caller"
            self._avatar.set(c.name, people.photo_for(contact),
                             (contact.phone_uid if contact else "") or shown_name)
            self._name.setText(shown_name)
            self._number.setText(self.ctx.fmt(c.number) if c.name else "")
            self._number.setVisible(bool(c.name))
            incoming = c.phase == CallPhase.INCOMING
            self._answer_box.setVisible(incoming)
            self._decline_box.setVisible(incoming)
            self._end.setVisible(not incoming)
            self._actions.setVisible(not incoming)
            self._status.setText({CallPhase.INCOMING: "Incoming call",
                                  CallPhase.DIALING: "Calling…",
                                  CallPhase.ACTIVE: "On call"}.get(c.phase, ""))
            self._dtmf.setText(c.dtmf)
            if c.phase == CallPhase.IDLE:
                self._tick.stop()
                self.keys.btn.setChecked(False)
                self.mute.btn.blockSignals(True)
                self.mute.btn.setChecked(False)
                self.mute.btn.blockSignals(False)
                self.mute.retheme(palette())
            else:
                self._tick.start()
            self._update_timer()
            self._update_codec()
        elif name in ("audio_link", "codec"):
            self._update_codec()
        elif name == "muted":
            self.mute.btn.blockSignals(True)
            self.mute.btn.setChecked(st.muted)
            self.mute.btn.blockSignals(False)
            self.mute.retheme(palette())
            self.mute.caption.setText("Unmute" if st.muted else "Mute")

    def _update_timer(self):
        c = self.ctx.state.call
        if c.phase == CallPhase.ACTIVE:
            self._timer_lbl.setText(history.format_timer(c.duration()))
        elif c.phase == CallPhase.DIALING:
            self._timer_lbl.setText("")
        else:
            self._timer_lbl.setText("")

    def _update_codec(self):
        st = self.ctx.state
        text = codec_label(st.audio_link, st.codec) if st.call.phase == CallPhase.ACTIVE else ""
        self._codec.setText(text)
        self._codec.setVisible(bool(text))

    # ── actions ──
    def _toggle_keypad(self, on: bool):
        self._keypad_box.setVisible(on)
        self._avatar.setVisible(not on)
        self.keys.caption.setText("Hide keypad" if on else "Keypad")

    def toggle_keypad(self):
        self.keys.btn.toggle()

    def toggle_mute(self):
        self.mute.btn.toggle()

    def send_digit(self, d: str):
        if self.ctx.state.call.phase in (CallPhase.ACTIVE, CallPhase.DIALING):
            self.ctx.command("dtmf", d)
            self.keypad.flash(d)
            if not self.keys.btn.isChecked():
                self.keys.btn.setChecked(True)

    def _audio_menu(self):
        st = self.ctx.state
        m = QMenu(self)
        out_menu = m.addMenu("Speaker")
        for d in ad.list_outputs():
            a = out_menu.addAction(d.description)
            a.setCheckable(True)
            a.setChecked(d.name == st.audio.output)
            a.triggered.connect(lambda _=False, n=d.name: self.ctx.command("audio_output", n))
        in_menu = m.addMenu("Microphone")
        for d in ad.list_inputs():
            a = in_menu.addAction(d.description)
            a.setCheckable(True)
            a.setChecked(d.name == st.audio.input)
            a.triggered.connect(lambda _=False, n=d.name: self.ctx.command("audio_input", n))
        m.addSeparator()
        holder = QWidget()
        h = QHBoxLayout(holder)
        h.setContentsMargins(12, 6, 12, 6)
        ic = QLabel()
        ic.setPixmap(icons.pixmap("speaker", palette().text_muted, 18))
        h.addWidget(ic)
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(0, 100)
        s.setValue(st.audio.volume)
        s.setMinimumWidth(180)
        s.setAccessibleName("Call volume")
        s.valueChanged.connect(lambda val: self.ctx.command("volume", val))
        h.addWidget(s)
        wa = QWidgetAction(m)
        wa.setDefaultWidget(holder)
        m.addAction(wa)
        top_left = self.audio.btn.mapToGlobal(self.audio.btn.rect().topLeft())
        m.exec(top_left - QPoint(0, m.sizeHint().height() + 6))
