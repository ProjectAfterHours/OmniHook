"""Telephone number entry: region, editable field, clear/backspace, voice, preview.

Accepts typed or pasted numbers in any format, international numbers,
vanity numbers (1-800-GO-CISCO), extensions (", 123", "; 123", "ext 123")
and contact names (for suggestions). The preview line shows exactly what
will be sent to the phone.
"""
from __future__ import annotations

from ui.design.typescale import fs

import re
from typing import Optional

import phonenumbers
from PyQt6.QtCore import QEvent, Qt, pyqtSignal
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLineEdit, QPushButton, QVBoxLayout, QWidget

from core import dialing
from core.intelligence import DialIntent, VoiceState, registry
from ui.design import icons
from ui.shell.components.region import RegionButton, detected_region
from ui.shell.widgets import IconButton, label, palette, polish

# Digits, dial symbols, letters (vanity numbers, names, "ext") and separators.
_ALLOWED = re.compile(r"[^0-9A-Za-z+*#,; \-().'&]")
_SEPS = re.compile(r"[ \-().]")
_NUMBER_START = re.compile(r"^[\s(]*[+\d]")


def is_name_query(raw: str) -> bool:
    """Typed text is a name to look up, not a number (it starts with a letter)."""
    return bool(raw) and dialing.has_letters(raw) and not _NUMBER_START.match(raw)


def normalise_input(text: str) -> str:
    """What to keep from typed/pasted text.

    Plain numbers lose their separators (they are re-formatted as you type).
    Text with letters is kept as typed: vanity numbers in capitals
    (1-800-GO-CISCO), names in their own case.
    """
    text = _ALLOWED.sub("", text or "")
    if not dialing.has_letters(text):
        return _SEPS.sub("", text)
    if _NUMBER_START.match(text):
        base, ext, _m, _p = dialing.split_extension(text)
        if ext:          # keep "ext"/"x" readable; capitalise the vanity part
            return base.upper() + text[len(base):]
        return text.upper()
    return text


def as_you_type(raw: str, region: str) -> str:
    """Format partial input for display; letters, codes, extensions and no-region stay as typed."""
    if not raw or not region or dialing.has_letters(raw) or any(c in raw for c in "*#,;"):
        return raw
    try:
        f = phonenumbers.AsYouTypeFormatter(region)
        out = ""
        for ch in raw:
            out = f.input_digit(ch)
        return out
    except Exception:
        return raw


def dial_hint(raw: str, region: str) -> str:
    """One line saying what will actually be dialled."""
    if not raw or is_name_query(raw):
        return ""
    plan = dialing.prepare_dial(raw, region)
    if not plan.number:
        return ""
    if plan.kind == "emergency":
        return "Emergency number: dialled exactly as typed"
    if plan.kind == "service":
        return "Service code: sent to your phone as typed"
    if plan.kind == "short":
        return "Short code: dialled as typed"
    if plan.kind in ("e164", "international") and plan.number.startswith("+"):
        text = f"Will dial {dialing.format_for_display(plan.number, None)}"
    elif dialing.has_letters(raw):
        text = f"Will dial {plan.number} (letters as keypad digits)"
    elif not region:
        return "Dialled as typed. Choose your country to format local numbers."
    else:
        return ""                     # not a complete number yet
    if plan.extension:
        if plan.extension_mode == "pause":
            text += f", then extension {plan.extension} after {plan.pause_seconds} s"
        else:
            text += f", then extension {plan.extension} when you press Send"
    return text


class VoiceButton(IconButton):
    """Microphone for voice dialling. Hidden unless the intelligence engine
    has registered an available provider (OmniHook has no recogniser itself)."""
    intent = pyqtSignal(object)            # DialIntent

    state_changed = pyqtSignal()

    _TIPS = {
        VoiceState.READY: "Dial by voice (Ctrl+Shift+V)",
        VoiceState.STARTING: "Getting ready… start talking when it says Listening",
        VoiceState.LISTENING: "Listening… click to stop",
        VoiceState.PROCESSING: "Working it out…",
        VoiceState.CONFIRM: "Check the number, then call",
        VoiceState.CHOOSE_CONTACT: "Several contacts matched: choose one",
        VoiceState.FAILED: "Didn't catch that. Click to try again",
        VoiceState.UNAVAILABLE: "Voice dialling is unavailable",
    }

    def __init__(self, parent=None):
        super().__init__("mic", "Dial by voice", kind="voice", color_role="accent", size=20)
        self.setAccessibleName("Dial by voice")
        self._provider = None
        self.state = VoiceState.UNAVAILABLE
        self.clicked.connect(self._clicked)
        registry.changed.connect(self._bind)
        self._bind()

    def _bind(self):
        p = registry.voice_provider()
        if p is self._provider:
            self.setVisible(p is not None)
            self.state_changed.emit()
            return
        if self._provider is not None:
            for sig, slot in ((self._provider.state_changed, self._set_state),
                              (self._provider.intent, self.intent.emit)):
                try:
                    sig.disconnect(slot)
                except (TypeError, RuntimeError):
                    pass
        self._provider = p
        if p is not None:
            p.state_changed.connect(self._set_state)
            p.intent.connect(self.intent.emit)
        self._set_state(VoiceState.READY if p else VoiceState.UNAVAILABLE)
        self.setVisible(p is not None)
        self.state_changed.emit()

    def _set_state(self, state):
        was, self.state = self.state, VoiceState(state)
        if (self.state == VoiceState.LISTENING) != (was == VoiceState.LISTENING):
            # Same chimes as dictation: rising when it can hear you, falling when it stops.
            from audio import chime
            chime.play("start" if self.state == VoiceState.LISTENING else "stop")
        self.setProperty("state", self.state.value)
        self.setToolTip(self._TIPS[self.state])
        self.setEnabled(self.state != VoiceState.UNAVAILABLE)
        self.set_icon("mic", "accent")                   # white on red: see retheme
        polish(self)
        self.state_changed.emit()

    def retheme(self, p):
        if getattr(self, "state", None) == VoiceState.LISTENING:
            self.setIcon(icons.icon("mic", "#ffffff", self._size))   # white on red, both themes
        else:
            super().retheme(p)

    def paintEvent(self, e):
        """A smooth circle behind the mic (red while listening), drawn here
        because stylesheet corners aren't antialiased and the button is taller
        than it is wide inside the number field."""
        from PyQt6.QtCore import QPointF, QRectF
        from PyQt6.QtGui import QColor, QPainter
        p = palette()
        fill = {VoiceState.LISTENING: p.danger_solid,
                VoiceState.PROCESSING: p.accent_soft}.get(self.state)
        if fill is None and self.underMouse() and self.isEnabled():
            fill = p.hover
        g = QPainter(self)
        g.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = QPointF(self.width() / 2, self.height() / 2)
        if fill:
            d = min(self.width(), self.height(), 36)
            g.setPen(Qt.PenStyle.NoPen)
            g.setBrush(QColor(fill))
            g.drawEllipse(QRectF(c.x() - d / 2, c.y() - d / 2, d, d))
        s = self.iconSize()
        mode = self.icon().Mode.Normal if self.isEnabled() else self.icon().Mode.Disabled
        pm = self.icon().pixmap(s, self.devicePixelRatioF(), mode)
        g.drawPixmap(QRectF(c.x() - s.width() / 2, c.y() - s.height() / 2, s.width(), s.height()),
                     pm, QRectF(pm.rect()))
        g.end()

    def enterEvent(self, e):
        super().enterEvent(e)
        self.update()

    def leaveEvent(self, e):
        super().leaveEvent(e)
        self.update()

    def _clicked(self):
        if not self._provider:
            return
        if self.state in (VoiceState.STARTING, VoiceState.LISTENING, VoiceState.PROCESSING):
            self._provider.cancel()
        else:
            self._provider.start()


class NumberEntry(QWidget):
    changed = pyqtSignal(str)          # raw text
    submitted = pyqtSignal()           # Enter
    navigate = pyqtSignal(int)         # Up/Down → suggestion list
    region_selected = pyqtSignal(str)

    def __init__(self, ctx, compact: bool = False, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._raw = ""
        self.source = "manual"         # manual | suggestion | voice
        self.voice_intent: Optional[DialIntent] = None
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)

        self.frame = QFrame()
        self.frame.setObjectName("NumberEntry")
        self.frame.setProperty("compact", compact)
        h = QHBoxLayout(self.frame)
        h.setContentsMargins(8, 6, 6, 6)
        h.setSpacing(4)
        self.region = RegionButton()
        self.region.region_selected.connect(self.region_selected)
        self.region.region_selected.connect(lambda r: ctx.command("region", r))
        h.addWidget(self.region)
        self.field = QLineEdit()
        # Short enough to fit beside the voice and clear buttons at any width.
        self.field.setPlaceholderText("Name or number")
        self.field.setAccessibleName("Number to dial")
        self.field.setClearButtonEnabled(False)
        self.field.textEdited.connect(self._on_edited)
        self.field.returnPressed.connect(self.submitted)
        self.field.installEventFilter(self)
        h.addWidget(self.field, 1)
        self.clear_btn = IconButton("close", "Clear (Esc)", color_role="text_muted", size=18)
        self.clear_btn.clicked.connect(self.clear)
        self.back_btn = IconButton("backspace", "Delete", color_role="text_muted", size=20)
        self.back_btn.setAutoRepeat(True)
        self.back_btn.setAutoRepeatDelay(450)
        self.back_btn.clicked.connect(self.backspace)
        self.voice = VoiceButton()
        self.voice.intent.connect(self.apply_voice_intent)
        for b in (self.clear_btn, self.back_btn, self.voice):
            h.addWidget(b)
        v.addWidget(self.frame)
        # A labeled way in to voice dialing, shown while the field is empty
        # (the microphone in the field alone was easy to miss).
        self.voice_chip = QPushButton()
        self.voice_chip.setProperty("kind", "chip")
        self.voice_chip.setCursor(Qt.CursorShape.PointingHandCursor)
        self.voice_chip.clicked.connect(self.voice.click)
        v.addWidget(self.voice_chip, 0, Qt.AlignmentFlag.AlignHCenter)
        # While listening, a thin line inside the pill moves with your voice,
        # like the speaker and microphone buttons during a call.
        from PyQt6.QtCore import QTimer
        from ui.shell.components.controls import LevelBar
        self._meter_row = QWidget()               # a thin strip just under the pill
        self._meter_row.setFixedHeight(6)
        v.addWidget(self._meter_row)
        self.voice_meter = LevelBar(self._meter_row)
        self._voice_meter_timer = QTimer(self, interval=50)
        self._voice_meter_timer.timeout.connect(self._tick_voice_meter)
        self.voice.state_changed.connect(self._update_voice_meter)
        self.voice.state_changed.connect(self._update_voice_chip)
        self.voice.state_changed.connect(self._voice_missed)
        self._voice_was = None
        self.voice_chip.hide()
        self._update_voice_chip()

        self.preview = label("", "caption")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setWordWrap(True)
        self.preview.setMinimumHeight(fs(18))
        self.preview.setAccessibleName("Number that will be dialled")
        v.addWidget(self.preview)

        ctx.state.changed.connect(self._on_state)
        self.region.set_region(ctx.state.region)
        self._refresh()

    # ── public ──
    def raw(self) -> str:
        return self._raw

    def plan(self) -> dialing.DialPlan:
        return dialing.prepare_dial(self._raw, self.ctx.state.region)

    def is_name_query(self) -> bool:
        return is_name_query(self._raw)

    def is_dialable(self) -> bool:
        if not self._raw or self.is_name_query():
            return False
        plan = self.plan()
        digits = re.sub(r"\D", "", plan.number)
        return bool(plan.number) and (len(digits) >= 3 or plan.kind in ("emergency", "service", "short"))

    def set_number(self, text: str, source: str = "manual"):
        self.source = source
        if source != "voice":
            self.voice_intent = None
        self._raw = normalise_input(text)
        self._refresh()
        self.changed.emit(self._raw)

    def append(self, d: str):
        self.source = "manual"
        pos = self.field.cursorPosition()
        if self.field.hasFocus() and pos < len(self.field.text()) and not self.field.hasSelectedText():
            text = self.field.text()
            self.set_number(text[:pos] + d + text[pos:])
            return
        self.set_number(self._raw + d)

    def backspace(self):
        if self.field.hasSelectedText():
            self.field.del_()
            self._on_edited(self.field.text())
            return
        self.set_number(self._raw[:-1], self.source if self._raw[:-1] else "manual")

    def clear(self):
        self.set_number("")
        self.field.setFocus()

    def focus(self):
        self.field.setFocus()
        self.field.end(False)

    def apply_voice_intent(self, intent: DialIntent):
        """Voice results fill the field and always wait for the user to confirm."""
        self.voice_intent = intent
        number = intent.number
        if not number and intent.contact_id:
            c = self.ctx.contacts.get(intent.contact_id)
            number = c.phone_number if c else ""
        if not number and getattr(intent, "query", ""):
            # Several contacts sound alike: show the name so the suggestions
            # list offers them to choose from.
            self.set_number(intent.query, source="voice")
        else:
            self.set_number(number, source="voice")

    # ── internals ──
    def _on_edited(self, text: str):
        self.source = "manual"
        self.voice_intent = None
        self._raw = normalise_input(text)
        self._refresh(keep_cursor=True)
        self.changed.emit(self._raw)

    def _refresh(self, keep_cursor: bool = False):
        region = self.ctx.state.region
        shown = as_you_type(self._raw, region)
        if self.field.text() != shown:
            pos = self.field.cursorPosition()
            at_end = pos >= len(self.field.text())
            self.field.setText(shown)
            self.field.setCursorPosition(len(shown) if (at_end or not keep_cursor) else min(pos, len(shown)))
        self.preview.setText(dial_hint(self._raw, region))
        has = bool(self._raw)
        self.clear_btn.setVisible(has)
        self.back_btn.setVisible(has)
        self.region.set_detected(detected_region(self._raw))
        self._update_voice_chip()

    _CHIP_TEXT = {
        VoiceState.READY: "Say a name or number",
        VoiceState.STARTING: "Getting ready…",
        VoiceState.LISTENING: "Listening… click to stop",
        VoiceState.PROCESSING: "Working it out…",
        VoiceState.FAILED: "Didn't catch that. Try again",
    }

    def _update_voice_chip(self):
        if not hasattr(self, "voice_chip"):
            return
        st = self.voice.state
        text = self._CHIP_TEXT.get(st)
        show = (not self.voice.isHidden() and text is not None
                and (not self._raw or st in (VoiceState.STARTING, VoiceState.LISTENING,
                                             VoiceState.PROCESSING)))
        self.voice_chip.setVisible(show)
        if show:
            self.voice_chip.setText(text)
            from ui.design import icons
            from ui.shell.widgets import palette
            p = palette()
            self.voice_chip.setIcon(icons.icon("mic", p.accent, 16))
            self.voice_chip.setToolTip("Dial by voice (Ctrl+Shift+V). Works offline; "
                                       "you confirm before anything is dialled.")

    def _update_voice_meter(self):
        on = self.voice.state == VoiceState.LISTENING
        if on and not self._voice_meter_timer.isActive():
            self.voice_meter.level = 0.0
            self._place_voice_meter()
            self.voice_meter.show()
            self._voice_meter_timer.start()
        elif not on and self._voice_meter_timer.isActive():
            self._voice_meter_timer.stop()
            self.voice_meter.hide()

    def _tick_voice_meter(self):
        from intelligence import mic
        self._place_voice_meter()                # the pill's text (and width) can change
        self.voice_meter.push(mic.current_level())

    def _place_voice_meter(self):
        """Under the pill's straight part, as wide as it."""
        c = self.voice_chip
        inset = c.height() // 2
        self.voice_meter.setGeometry(c.x() + inset, 2, max(0, c.width() - 2 * inset), 3)

    def _voice_missed(self):
        """Nothing understood: say which microphone was listening, since the
        wrong one picked by accident is the usual reason."""
        st, was = self.voice.state, self._voice_was
        self._voice_was = st
        if st != VoiceState.FAILED or was == VoiceState.FAILED or not self.isVisible():
            return
        from core.services import audio_devices as ad
        from ui.shell.components.toast import show_toast
        w = getattr(self.ctx, "audio_devices", None)
        devices = w.inputs() if w is not None else ad.list_inputs()
        mic = ad.short_label(self.ctx.state.audio.input, devices)
        show_toast(self, f"Didn't catch that.\nListening with: {mic}", below=self.frame)

    def start_voice(self):
        if not self.voice.isHidden() and self.voice.isEnabled():
            self.voice.click()

    def _on_state(self, name: str):
        if name == "region":
            self.region.set_region(self.ctx.state.region)
            self._refresh()

    def eventFilter(self, obj, e):
        if obj is self.field:
            if e.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
                self.frame.setProperty("focused", e.type() == QEvent.Type.FocusIn)
                polish(self.frame)
            elif e.type() == QEvent.Type.KeyPress:
                k = e.key()
                if k in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                    self.navigate.emit(-1 if k == Qt.Key.Key_Up else 1)
                    return True
                if k == Qt.Key.Key_Escape and self._raw:
                    self.clear()
                    return True
        return super().eventFilter(obj, e)

    def retheme(self, p):
        pass
