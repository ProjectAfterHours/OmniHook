"""In-call controls shared by the call screen and the compact window.

Mute · Keypad · Hold (when the phone supports it) · Audio, then End — or
Decline/Answer while ringing — plus "Send extension" when one is waiting.
Every button sends a command; what is shown follows AppState only.
"""
from __future__ import annotations

from PyQt6.QtCore import QPoint, QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QHBoxLayout, QLabel, QMenu, QPushButton, QSlider, QVBoxLayout, QWidget, QWidgetAction,
)

from core.services import audio_devices as ad
from core.state import CallPhase
from ui.design import icons
from ui.shell.widgets import label, palette


class RoundAction(QWidget):
    """Round button with a caption below (Mute, Keypad, Hold, Audio)."""

    def __init__(self, icon_name: str, text: str, checkable: bool = False,
                 checked_icon: str | None = None, size: int = 56, parent=None):
        super().__init__(parent)
        self.icon_name, self.checked_icon = icon_name, checked_icon or icon_name
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)
        self.btn = QPushButton()
        self.btn.setProperty("kind", "toggle")
        self.btn.setCheckable(checkable)
        isz = 24 if size >= 52 else 20
        self.btn.setIconSize(QSize(isz, isz))
        if size != 56:
            self.btn.setStyleSheet(f"QPushButton {{ min-width: {size}px; max-width: {size}px; "
                                   f"min-height: {size}px; max-height: {size}px; "
                                   f"border-radius: {size // 2}px; }}")
        self.btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn.setAccessibleName(text)
        self.btn.toggled.connect(lambda _: self.retheme(palette()))
        v.addWidget(self.btn, 0, Qt.AlignmentFlag.AlignHCenter)
        self.caption = label(text, "caption")
        self.caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(self.caption)
        self._isz = isz
        self.retheme(palette())

    def retheme(self, p):
        on = self.btn.isCheckable() and self.btn.isChecked()
        self.btn.setIcon(icons.icon(self.checked_icon if on else self.icon_name,
                                    p.window if on else p.text, self._isz))

    def set_checked_quietly(self, on: bool):
        self.btn.blockSignals(True)
        self.btn.setChecked(on)
        self.btn.blockSignals(False)
        self.retheme(palette())


def round_call_button(icon_name: str, tone: str, tip: str, size: int = 56) -> QPushButton:
    b = QPushButton()
    b.setProperty("kind", "call")
    b.setProperty("tone", tone)
    b.setToolTip(tip)
    b.setAccessibleName(tip.split(" (")[0])
    isz = 26 if size >= 52 else 22
    b.setIconSize(QSize(isz, isz))
    if size != 56:
        b.setStyleSheet(f"QPushButton {{ min-width: {size}px; max-width: {size}px; "
                        f"min-height: {size}px; max-height: {size}px; border-radius: {size // 2}px; }}")
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b._icon_name = icon_name
    b._isz = isz
    return b


def captioned(btn: QPushButton, text: str) -> QWidget:
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(8)
    v.addWidget(btn, 0, Qt.AlignmentFlag.AlignHCenter)
    cap = label(text, "caption")
    cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
    v.addWidget(cap)
    return w


class CallControls(QWidget):
    keypad_toggled = pyqtSignal(bool)

    def __init__(self, ctx, compact: bool = False, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        size = 48 if compact else 56
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(14 if compact else 22)

        self.ext_btn = QPushButton()
        self.ext_btn.setProperty("kind", "primary")
        self.ext_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ext_btn.clicked.connect(lambda: ctx.command("send_extension"))
        v.addWidget(self.ext_btn, 0, Qt.AlignmentFlag.AlignHCenter)

        self.actions = QWidget()
        ah = QHBoxLayout(self.actions)
        ah.setContentsMargins(0, 0, 0, 0)
        ah.setSpacing(14 if compact else 28)
        ah.addStretch(1)
        self.mute = RoundAction("mic", "Mute", checkable=True, checked_icon="mic-off", size=size)
        self.mute.btn.setToolTip("Mute microphone (M)")
        self.mute.btn.toggled.connect(lambda on: ctx.command("mute", on))
        self.keys = RoundAction("keypad", "Keypad", checkable=True, size=size)
        self.keys.btn.setToolTip("Show keypad (K)")
        self.keys.btn.toggled.connect(self._on_keys)
        self.hold = RoundAction("pause", "Hold", checkable=True, checked_icon="play", size=size)
        self.hold.btn.setToolTip("Put the call on hold (H)")
        self.hold.btn.clicked.connect(self._on_hold)
        self.audio = RoundAction("speaker", "Audio", size=size)
        self.audio.btn.setToolTip("Speaker, microphone and volume")
        self.audio.btn.clicked.connect(self._audio_menu)
        self.add = RoundAction("user-plus", "Add", size=size)
        self.add.btn.setToolTip("Call someone else; this call goes on hold")
        self.add.btn.clicked.connect(self._on_add)
        for w in (self.mute, self.keys, self.hold, self.add, self.audio):
            ah.addWidget(w)
        ah.addStretch(1)
        v.addWidget(self.actions)

        bottom = QHBoxLayout()
        bottom.setSpacing(48 if compact else 64)
        bottom.addStretch(1)
        self.decline = round_call_button("phone-end", "danger", "Decline (Esc)", size)
        self.decline.clicked.connect(lambda: ctx.command("decline"))
        self.answer = round_call_button("phone-filled", "success", "Answer (Enter)", size)
        self.answer.clicked.connect(lambda: ctx.command("answer"))
        self.end = round_call_button("phone-end", "danger", "End call (Ctrl+E)", size)
        self.end.clicked.connect(lambda: ctx.command("hangup"))
        self.decline_box = captioned(self.decline, "Decline")
        self.answer_box = captioned(self.answer, "Answer")
        for b in (self.decline_box, self.end, self.answer_box):
            bottom.addWidget(b)
        bottom.addStretch(1)
        v.addLayout(bottom)

        ctx.state.changed.connect(self._on_state)
        self.refresh()
        self.retheme(palette())

    def retheme(self, p):
        for b in (self.decline, self.answer, self.end):
            b.setIcon(icons.icon(b._icon_name, p.on_solid, b._isz))
        for r in (self.mute, self.keys, self.hold, self.add, self.audio):
            r.retheme(p)

    def _on_state(self, name):
        if name in ("call", "muted", "features", "call_ops", "pending_op", "calls"):
            self.refresh()

    def refresh(self):
        st = self.ctx.state
        c = st.call
        incoming = c.phase == CallPhase.INCOMING
        self.answer_box.setVisible(incoming)
        self.decline_box.setVisible(incoming)
        self.end.setVisible(not incoming)
        self.actions.setVisible(not incoming)
        ops = st.call_ops
        multi = len(st.calls) > 1
        if st.capabilities.known:
            # The phone's call list decides: Hold/Resume only with a single call
            # (with two calls, Swap in the call panel does the same job).
            hold_op = ops.get("hold") or ops.get("resume")
            self.hold.setVisible(hold_op is not None or (st.features.hold and not multi))
            self.hold.btn.setEnabled(hold_op is not None and hold_op.enabled and not st.pending_op)
        else:
            self.hold.setVisible(st.features.hold)
            self.hold.btn.setEnabled(c.phase == CallPhase.ACTIVE)
        add = ops.get("add_call")
        # Shown with one call or a conference; with a call on hold, merge or end it first.
        self.add.setVisible(add is not None and add.enabled)
        self.add.btn.setEnabled(bool(add and add.enabled and not st.pending_op))
        if add is not None:
            self.add.btn.setToolTip(add.reason)
        self.hold.set_checked_quietly(c.held)
        self.hold.caption.setText("Resume" if c.held else "Hold")
        self.hold.btn.setToolTip("Resume the call (H)" if c.held else "Put the call on hold (H)")
        self.mute.set_checked_quietly(st.muted)
        self.mute.caption.setText("Unmute" if st.muted else "Mute")
        ext = c.extension if c.extension_mode == "wait" and c.phase == CallPhase.ACTIVE else ""
        self.ext_btn.setText(f"Send extension {ext}")
        self.ext_btn.setToolTip("Sends the extension as keypad tones (Ctrl+Enter)")
        self.ext_btn.setVisible(bool(ext))
        if c.phase == CallPhase.IDLE and self.keys.btn.isChecked():
            self.keys.btn.setChecked(False)

    def _on_keys(self, on: bool):
        self.keys.caption.setText("Hide keypad" if on else "Keypad")
        self.keypad_toggled.emit(on)

    def _on_hold(self):
        # The phone confirms the hold; until then keep showing the real state.
        self.hold.set_checked_quietly(self.ctx.state.call.held)
        self.ctx.command("hold")

    def _on_add(self):
        from ui.shell.components.multicall import AddCallDialog
        dlg = AddCallDialog(self.ctx, self.window())
        if dlg.exec() and dlg.number:
            self.ctx.command("add_call", dlg.number)

    def toggle_keypad(self):
        self.keys.btn.toggle()

    def toggle_mute(self):
        self.mute.btn.toggle()

    def _audio_menu(self):
        st = self.ctx.state
        w = self.ctx.audio_devices
        outs = w.outputs() if w is not None else ad.list_outputs()
        ins = w.inputs() if w is not None else ad.list_inputs()
        m = QMenu(self)
        for title, devices, sel, cmd in (("Speaker", outs, st.audio.output, "audio_output"),
                                         ("Microphone", ins, st.audio.input, "audio_input")):
            sub = m.addMenu(title)
            for d in devices:
                a = sub.addAction(ad.friendly_name(d.description) if d.name else "System default")
                a.setCheckable(True)
                a.setChecked(d.name == sel)
                a.triggered.connect(lambda _=False, n=d.name, c=cmd: self.ctx.command(c, n))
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
        btn = self.audio.btn
        m.exec(btn.mapToGlobal(btn.rect().topLeft()) - QPoint(0, m.sizeHint().height() + 6))
