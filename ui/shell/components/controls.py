"""Call button, contact suggestions, audio device selector, connection indicator."""
from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QEvent, QObject, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QMenu, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from core.services import audio_devices as ad
from core.services import people
from core.state import Connection
from ui.design import icons
from ui.shell.lists import RowList
from ui.shell.widgets import BatteryGlyph, SignalBars, StatusDot, label, palette, polish


# ── Call button ──────────────────────────────────────────────────────────────

class CallButton(QPushButton):
    """Green call control. The handset stays visible when disabled, and the
    tooltip says why calling is unavailable."""

    def __init__(self, text: str = "Call", round_: bool = False, parent=None):
        super().__init__(parent)
        self._label = text
        self.setProperty("kind", "dial")
        self.setProperty("round", round_)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName("Call")
        self.setIconSize(QSize(22, 22))
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._reason = ""
        self.set_show_text(not round_)
        self.retheme(palette())

    def retheme(self, p):
        self.setIcon(icons.icon("phone-filled", p.on_solid, 22, disabled_color=p.text_muted))

    def set_show_text(self, on: bool):
        self.setProperty("round", not on)
        self.setText(self._label if on else "")
        polish(self)

    def set_label(self, text: str):
        self._label = text
        if self.text():
            self.setText(text)
        self.setAccessibleName(text)

    def set_state(self, enabled: bool, reason: str = "", target: str = ""):
        """reason: why it's disabled; target: who/what will be called."""
        self.setEnabled(enabled)
        self._reason = reason
        if enabled:
            self.setToolTip(f"Call {target} (Enter)" if target else "Call (Enter)")
        else:
            self.setToolTip(reason or "Enter a number to call")
        self.setAccessibleDescription(self.toolTip())

    @property
    def reason(self) -> str:
        return self._reason


# ── Contact suggestions ──────────────────────────────────────────────────────

class ContactSuggestions(QFrame):
    """Matching contacts for what's typed. Click a row to fill the number,
    the green handset to call straight away."""
    picked = pyqtSignal(object)        # Suggestion
    call = pyqtSignal(object)          # Suggestion

    def __init__(self, ctx, title: bool = True, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.setObjectName("Suggestions")
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 8, 6, 6)
        v.setSpacing(2)
        self.title = label("Suggestions", "section")
        self.title.setContentsMargins(10, 0, 0, 4)
        # The heading keeps its height and stays at the top; the list or the
        # empty message takes the rest (it used to share the space and drift
        # to the middle when there was nothing to list).
        self.title.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.title.setVisible(title)
        v.addWidget(self.title)
        self.list = RowList(show_call=True)
        self.list.setAccessibleName("Contact suggestions")
        self.list.activated_row.connect(lambda r: self.picked.emit(r["payload"]))
        self.list.clicked.connect(self._clicked)
        self.list.delegate.call_clicked.connect(lambda r: self.call.emit(r["payload"]))
        v.addWidget(self.list, 1)
        self.empty = label("", "caption")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        self.empty.setContentsMargins(12, 12, 12, 12)
        v.addWidget(self.empty, 1)
        self.items: list = []

    def _clicked(self, index):
        row = self.list.model_.rows()[index.row()]
        if row["kind"] == "item":
            self.picked.emit(row["payload"])

    def update_for(self, query: str, limit: int = 8):
        idx = self.ctx.suggestions
        idx.set_region(self.ctx.state.region)
        self.items = idx.suggest(query, limit)
        rows = []
        for s in self.items:
            number = self.ctx.fmt(s.number)
            sub = " · ".join(x for x in (s.label, number) if x)
            if s.reason == "organization" and s.organization:
                sub = f"{s.organization} · {sub}"
            rows.append({"kind": "item", "title": s.name, "subtitle": sub, "name": s.name,
                         "photo": people.photo_for(s.contact),
                         "key": getattr(s.contact, "phone_uid", "") or s.name,
                         "number": s.number, "star": s.favorite, "payload": s,
                         "id": (s.contact_id, s.number)})
        self.list.set_rows(rows)
        if rows:
            self.list.setCurrentIndex(self.list.model_.index(0))
        q = (query or "").strip()
        self.title.setText("Suggestions" if q else "Favorites and frequent")
        self.empty.setText("" if rows else ("No matching contacts" if q else
                                            "Favorites and people you call often appear here"))
        self.empty.setVisible(not rows)
        self.list.setVisible(bool(rows))
        return self.items

    def move(self, step: int):
        rows = self.list.model_.rows()
        if not rows:
            return
        i = self.list.currentIndex().row() if self.list.currentIndex().isValid() else -1
        j = max(0, min(len(rows) - 1, i + step))
        self.list.setCurrentIndex(self.list.model_.index(j))

    def current(self):
        r = self.list.current_row()
        return r["payload"] if r else None

    def preferred_height(self, max_rows: int) -> int:
        n = min(max_rows, max(1, len(self.items)))
        from ui.design.typescale import fs
        from ui.shell.lists import ROW_H
        return 8 + 6 + (fs(22) if self.title.isVisible() else 0) + n * fs(ROW_H)


# ── Audio devices ────────────────────────────────────────────────────────────

class LevelBar(QWidget):
    """A thin accent-coloured line along the bottom of a speaker/mic button
    that stretches with the call audio level, so you can see sound is flowing
    each way. Jumps up at once, settles back smoothly."""

    FALL = 0.06            # how much it settles per tick (ticks are 50 ms)

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.level = 0.0
        self.hide()

    def push(self, level: float):
        level = max(0.0, min(1.0, level))
        new = level if level > self.level else max(level, self.level - self.FALL)
        if abs(new - self.level) > 0.002:
            self.level = new
            self.update()

    def place(self):
        """Sit inside the pill's straight part, just above its bottom edge."""
        btn = self.parentWidget()
        inset = btn.height() // 2
        self.setGeometry(inset, btn.height() - 6, max(0, btn.width() - 2 * inset), 3)

    def paintEvent(self, _e):
        p = palette()
        qp = QPainter(self)
        qp.setRenderHint(QPainter.RenderHint.Antialiasing)
        qp.setPen(Qt.PenStyle.NoPen)
        track = QColor(p.accent)
        track.setAlphaF(0.18)
        r = self.height() / 2
        qp.setBrush(track)
        qp.drawRoundedRect(QRectF(self.rect()), r, r)
        w = self.width() * self.level
        if w >= 1:
            qp.setBrush(QColor(p.accent))
            qp.drawRoundedRect(QRectF(0, 0, w, self.height()), r, r)
        qp.end()


class _PlaceOnResize(QObject):
    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Type.Resize:
            bar = getattr(obj, "_level", None)
            if bar is not None:
                bar.place()
        return False


class AudioSelector(QWidget):
    """Speaker and microphone pickers (plus mute during calls), one click away.
    Uses the same commands as Settings; no separate audio routing."""

    def __init__(self, ctx, show_mute: bool = False, compact: bool = False, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._compact = compact
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        h.addStretch(1)
        self.speaker = self._chip("speaker", "Speaker")
        self.speaker.clicked.connect(lambda: self._menu(self.speaker, out=True))
        self.mic = self._chip("mic", "Microphone")
        self.mic.clicked.connect(lambda: self._menu(self.mic, out=False))
        h.addWidget(self.speaker)
        h.addWidget(self.mic)
        self.mute = None
        if show_mute:
            self.mute = self._chip("mic-off", "Mute")
            self.mute.setCheckable(True)
            self.mute.toggled.connect(lambda on: ctx.command("mute", on))
            h.addWidget(self.mute)
        h.addStretch(1)
        # Level meters (during calls): what the phone sends to the speaker,
        # and what the microphone sends to the phone.
        self._placer = _PlaceOnResize(self)
        for btn in (self.speaker, self.mic):
            btn._level = LevelBar(btn)
            btn.installEventFilter(self._placer)
        self._meter_timer = QTimer(self)
        self._meter_timer.setInterval(50)
        self._meter_timer.timeout.connect(self._tick_meters)
        w = ctx.audio_devices
        if w is not None:
            w.changed.connect(self.refresh)
        ctx.state.changed.connect(lambda n: n in ("audio", "muted", "call") and self.refresh())
        self.refresh()

    def _chip(self, icon_name: str, name: str) -> QPushButton:
        b = QPushButton()
        b.setProperty("kind", "device")
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setIconSize(QSize(16, 16))
        b.setAccessibleName(name)
        b._icon = icon_name
        b.setMaximumWidth(150 if self._compact else 220)
        return b

    def _devices(self, out: bool) -> list:
        w = self.ctx.audio_devices
        if w is not None:
            return w.outputs() if out else w.inputs()
        return ad.list_outputs() if out else ad.list_inputs()

    def refresh(self):
        st = self.ctx.state
        p = palette()
        for btn, out, sel in ((self.speaker, True, st.audio.output), (self.mic, False, st.audio.input)):
            text, ok = ad.selection_label(sel, self._devices(out))
            short = ad.friendly_name(text) if ok else text
            fm = btn.fontMetrics()
            btn.setText(fm.elidedText(short, Qt.TextElideMode.ElideRight, btn.maximumWidth() - 40))
            kind = "Speaker" if out else "Microphone"
            btn.setToolTip(f"{kind}: {text}" + ("" if ok else
                           ". It is not connected, so the system default is used."))
            btn.setProperty("unavailable", not ok)
            btn.setIcon(icons.icon(btn._icon, p.warning if not ok else p.text_muted, 16))
            polish(btn)
        self._meters_on(bool(st.in_call and getattr(self.ctx, "call_levels", None)))
        if self.mute is not None:
            self.mute.blockSignals(True)
            self.mute.setChecked(st.muted)
            self.mute.blockSignals(False)
            self.mute.setText("Muted" if st.muted else "Mute")
            self.mute.setIcon(icons.icon("mic-off" if st.muted else "mic",
                                         p.danger if st.muted else p.text_muted, 16))
            self.mute.setVisible(st.in_call)

    def retheme(self, p):
        self.refresh()

    def _meters_on(self, on: bool):
        for btn in (self.speaker, self.mic):
            bar = btn._level
            if on and not bar.isVisible():
                bar.level = 0.0
                bar.place()
                bar.show()
            elif not on:
                bar.hide()
        if on and not self._meter_timer.isActive():
            self._meter_timer.start()
        elif not on:
            self._meter_timer.stop()

    def _tick_meters(self):
        get = getattr(self.ctx, "call_levels", None)
        if get is None or not self.isVisible():
            return
        try:
            spk, mic = get()
        except Exception:
            spk = mic = 0.0
        self.speaker._level.push(spk)
        self.mic._level.push(mic)

    def _menu(self, btn: QPushButton, out: bool):
        st = self.ctx.state
        selected = st.audio.output if out else st.audio.input
        m = QMenu(self)
        m.setToolTipsVisible(True)
        devices = self._devices(out)
        names = {d.name for d in devices}
        for d in devices:
            a = m.addAction(ad.friendly_name(d.description) if d.name else "System default")
            a.setToolTip(d.description)
            a.setCheckable(True)
            a.setChecked(d.name == selected)
            a.triggered.connect(lambda _=False, n=d.name: self._choose(out, n))
        if selected and selected not in names:
            m.addSeparator()
            gone = m.addAction(f"{selected.rsplit('.', 1)[-1]} (not connected)")
            gone.setEnabled(False)
        m.addSeparator()
        m.addAction("Audio settings…").triggered.connect(lambda: self.ctx.command("navigate", "settings"))
        m.exec(btn.mapToGlobal(btn.rect().bottomLeft()))

    def _choose(self, out: bool, name: str):
        st = self.ctx.state
        if name == (st.audio.output if out else st.audio.input):
            return
        self.ctx.command("audio_output" if out else "audio_input", name)
        # Say what changed: one click here changes calls (and dial by voice).
        from ui.shell.components.toast import show_toast
        what = "Speaker" if out else "Microphone"
        show_toast(self, f"{what}: {ad.short_label(name, self._devices(out))}")


# ── Compact connection indicator ─────────────────────────────────────────────

class ConnectionIndicator(QWidget):
    """One line: status dot, phone name, signal and battery."""
    clicked = pyqtSignal()

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        self.dot = StatusDot()
        self.name = label("", "")
        self.name.setMinimumWidth(20)
        self.signal = SignalBars()
        self.battery = BatteryGlyph()
        h.addWidget(self.dot)
        h.addWidget(self.name, 1)
        h.addWidget(self.signal)
        h.addWidget(self.battery)
        state.changed.connect(lambda n: n in ("connection", "device_name", "phone", "call",
                                              "audio_link", "features") and self.refresh())
        self.refresh()

    def refresh(self):
        role, text, tip = status_summary(self.state)
        self.dot.set_role(role)
        fm = self.name.fontMetrics()
        self.name.setText(fm.elidedText(text, Qt.TextElideMode.ElideRight, 170))
        on = self.state.connected
        self.signal.set_level(self.state.phone.signal if on else None)
        self.battery.set_level(self.state.phone.battery if on else None)
        self.signal.setVisible(on and self.state.phone.signal is not None)
        self.battery.setVisible(on and self.state.phone.battery is not None)
        self.setToolTip(tip)

    def mouseReleaseEvent(self, e):
        self.clicked.emit()


def status_summary(st) -> tuple[str, str, str]:
    """(dot role, short text, tooltip) for the phone connection."""
    name = st.device_name or "Phone"
    c = st.connection
    if c == Connection.BT_OFF:
        return "danger", "Bluetooth is off", "Bluetooth is off"
    if c == Connection.CONNECTING:
        return "warning", "Connecting…", f"Connecting to {name}…"
    if c != Connection.CONNECTED:
        return "text_muted", "Not connected", "No phone connected"
    bits = [f"{name}: connected"]
    if st.phone.battery is not None:
        bits.append(f"battery about {st.phone.battery_percent}%")
    if st.phone.signal is not None:
        bits.append(f"signal {st.phone.signal} of 5")
    return "success", name, ", ".join(bits)


def voice_quality(st) -> tuple[str, str]:
    """(label, detail) separating HD *capability* from the codec *in use*."""
    link = st.audio_link or {}
    if st.in_call and link.get("running"):
        rate = int(link.get("sample_rate", 0) or 0)
        codec = link.get("codec", "")
        if rate >= 16000:
            return "HD voice", f"{codec} · {rate // 1000} kHz wideband"
        return "Standard voice", f"{codec} · {rate // 1000} kHz narrowband" if rate else codec
    f = st.features
    if not f.known:
        return "", ""
    return ("HD voice capable", "Phone and OmniHook both support mSBC") if f.hd_voice else \
        ("Standard voice", "HD voice (mSBC) is not available with this phone")
