"""Persistent navigation sidebar with the phone status card."""
from __future__ import annotations

from PyQt6.QtCore import QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetrics
from PyQt6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from core.services import history
from core.state import AppState, CallPhase, Connection
from ui.design import icons
from ui.shell.widgets import (
    BatteryGlyph, IconButton, SignalBars, StatusDot, label, palette, polish,
)

class CountBadge(QLabel):
    """Unread or missed count: a soft red pill with a white number, painted
    with antialiasing so it stays round at any display scaling."""
    H = 18

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def fit(self):
        f = QFont(self.font())          # its own copy: the stylesheet can't reset it
        f.setPixelSize(11)
        f.setWeight(QFont.Weight.Bold)
        self._font = f
        w = max(self.H, QFontMetrics(f).horizontalAdvance(self.text()) + 12)
        self.resize(w, self.H)

    def paintEvent(self, e):
        from PyQt6.QtGui import QPainter
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(palette().danger_solid))
        r = QRectF(self.rect())
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        p.setPen(QColor("#ffffff"))
        p.setFont(getattr(self, "_font", self.font()))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.text())
        p.end()


NAV = [("contacts", "Contacts", "users", "Ctrl+1"),
       ("favorites", "Favorites", "star", "Ctrl+2"),
       ("recents", "Recents", "clock", "Ctrl+3"),
       ("dialer", "Dialer", "keypad", "Ctrl+4"),
       ("messages", "Messages", "message", "Ctrl+5"),
       ("phone_screen", "Phone screen", "screen", "Ctrl+8")]
NAV_BOTTOM = [("settings", "Settings", "settings", "Ctrl+6"),
              ("diagnostics", "Diagnostics", "pulse", "Ctrl+7")]

FULL_W = 232
RAIL_W = 68


class NavButton(QPushButton):
    def __init__(self, key: str, text: str, icon_name: str, shortcut: str):
        super().__init__(text)
        self.key, self.full_text, self.icon_name = key, text, icon_name
        self.setProperty("nav", True)
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(f"{text} ({shortcut})")
        self.setAccessibleName(text)
        self.setIconSize(QSize(20, 20))
        self._badge = CountBadge(self)
        self._badge.hide()
        self.retheme(palette())

    def retheme(self, p):
        self.setIcon(icons.icon(self.icon_name, p.text, 20))

    def set_badge(self, n: int):
        self._badge.setText(str(min(n, 99)))
        self._badge.setVisible(n > 0)
        self._badge.fit()
        self._place_badge()

    def set_compact(self, compact: bool):
        self.setText("" if compact else self.full_text)
        self.setStyleSheet("text-align: center; padding: 0;" if compact else "")
        self._place_badge()

    def _place_badge(self):
        b = self._badge
        w = b.width()
        if self.text():
            b.move(self.width() - w - 10, (self.height() - 18) // 2)
        else:
            b.move(self.width() - w - 4, 2)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place_badge()


class DeviceCard(QFrame):
    connect_clicked = pyqtSignal()
    details_clicked = pyqtSignal()

    def __init__(self, state: AppState, parent=None):
        super().__init__(parent)
        self.state = state
        self.setObjectName("DeviceCard")
        self.setProperty("clickable", True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAccessibleName("Phone details")
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 12, 14, 12)
        v.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.dot = StatusDot()
        self.name = label("No phone", "title")
        self.name.setMinimumWidth(10)
        top.addWidget(self.dot)
        top.addWidget(self.name, 1)
        self.signal = SignalBars()
        self.battery = BatteryGlyph()
        top.addWidget(self.signal)
        top.addWidget(self.battery)
        v.addLayout(top)
        self.status = label("", "caption")
        v.addWidget(self.status)
        self.btn = QPushButton("Connect")
        self.btn.setProperty("kind", "primary")
        self.btn.clicked.connect(self.connect_clicked)
        v.addWidget(self.btn)
        self._compact = False
        state.changed.connect(self._on_state)
        self.refresh()

    def _on_state(self, name):
        if name in ("connection", "device_name", "phone", "devices", "codec", "features",
                    "call", "audio_link", "setup"):
            self.refresh()

    def refresh(self):
        st = self.state
        c = st.connection
        name = st.device_name or ("No phone" if not st.devices else st.devices[0].get("name", "Phone"))
        fm = self.name.fontMetrics()
        self.name.setText(fm.elidedText(name, Qt.TextElideMode.ElideRight, 112))
        self.name.setToolTip(name)
        role, text = {
            Connection.CONNECTED: ("success", "Connected"),
            Connection.CONNECTING: ("warning", "Connecting…"),
            Connection.DISCONNECTED: ("text_muted", "Not connected"),
            Connection.BT_OFF: ("danger", "Bluetooth is off"),
        }[c]
        if c == Connection.CONNECTED:
            from ui.shell.components.controls import voice_quality
            quality, _ = voice_quality(st)
            if st.in_call:
                text = "On call" + (f" · {quality}" if quality in ("HD voice", "Standard voice") else "")
            elif st.features.hd_voice:
                text = "Connected · HD capable"
        needs_setup = (c not in (Connection.CONNECTED, Connection.BT_OFF)
                       and bool(st.setup.problems))
        if needs_setup:
            role, text = "danger", "Set-up needed"
        self.dot.set_role(role)
        self.status.setText(text)
        self.signal.set_level(st.phone.signal if c == Connection.CONNECTED else None)
        self.battery.set_level(st.phone.battery if c == Connection.CONNECTED else None,
                               st.phone.charging if c == Connection.CONNECTED else None)
        self.btn.setText("Fix set-up" if needs_setup else "Connect")
        self.btn.setVisible((needs_setup or (c == Connection.DISCONNECTED and bool(st.devices)))
                            and not self._compact)
        bits = [f"{name}: {text}"]
        if c == Connection.CONNECTED and st.phone.battery is not None:
            bits.append(f"Battery about {st.phone.battery_percent}%"
                        + (", charging" if st.phone.charging else ""))
        if c == Connection.CONNECTED and st.phone.signal is not None:
            bits.append(f"Signal {st.phone.signal} of 5")
        bits.append("Click for phone details")
        self.setToolTip("\n".join(bits))

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and not self.btn.underMouse():
            self.details_clicked.emit()
        super().mouseReleaseEvent(e)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.details_clicked.emit()
            return
        super().keyPressEvent(e)

    def set_compact(self, compact: bool):
        self._compact = compact
        for w in (self.name, self.status, self.signal, self.battery):
            w.setVisible(not compact)
        self.layout().setContentsMargins(*((10, 10, 10, 10) if compact else (14, 12, 14, 12)))
        self.refresh()
        if compact:
            self.signal.hide()
            self.battery.hide()


class CallBar(QFrame):
    """Shown in the sidebar while on a call and viewing another page."""
    clicked = pyqtSignal()

    def __init__(self, state: AppState, parent=None):
        super().__init__(parent)
        self.state = state
        self.setObjectName("CallBar")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Return to call")
        h = QHBoxLayout(self)
        h.setContentsMargins(12, 8, 12, 8)
        h.setSpacing(8)
        self.icon = QLabel()
        self.text = QLabel("")
        h.addWidget(self.icon)
        h.addWidget(self.text, 1)
        self._t = QTimer(self, interval=1000)
        self._t.timeout.connect(self.refresh)
        self._compact = False
        self.retheme(palette())

    def retheme(self, p):
        self.icon.setPixmap(icons.pixmap("phone-filled", p.on_solid, 16))

    def set_compact(self, compact: bool):
        self._compact = compact
        self.text.setVisible(not compact)

    def refresh(self):
        c = self.state.call
        if c.phase == CallPhase.ACTIVE:
            self.text.setText(f"On call · {history.format_timer(c.duration())}")
        elif c.phase == CallPhase.DIALING:
            self.text.setText("Calling…")
        else:
            self.text.setText("Incoming call")

    def showEvent(self, e):
        self.refresh()
        self._t.start()
        super().showEvent(e)

    def hideEvent(self, e):
        self._t.stop()
        super().hideEvent(e)

    def mouseReleaseEvent(self, e):
        self.clicked.emit()


class Sidebar(QWidget):
    navigate = pyqtSignal(str)
    connect_clicked = pyqtSignal()
    details_clicked = pyqtSignal()
    return_to_call = pyqtSignal()

    def __init__(self, state: AppState, parent=None):
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.state = state
        v = QVBoxLayout(self)
        v.setContentsMargins(12, 14, 12, 14)
        v.setSpacing(4)
        self.card = DeviceCard(state)
        self.card.connect_clicked.connect(self.connect_clicked)
        self.card.details_clicked.connect(self.details_clicked)
        v.addWidget(self.card)
        v.addSpacing(8)
        self.callbar = CallBar(state)
        self.callbar.clicked.connect(self.return_to_call)
        self.callbar.hide()
        v.addWidget(self.callbar)
        v.addSpacing(4)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons: dict[str, NavButton] = {}
        for key, text, ic, sc in NAV:
            b = self._add(key, text, ic, sc)
            v.addWidget(b)
        v.addStretch(1)
        for key, text, ic, sc in NAV_BOTTOM:
            v.addWidget(self._add(key, text, ic, sc))
        self.dragged_w = 0          # 0 = follows the text size
        self._compact = False
        self.setFixedWidth(self.full_width())
        state.changed.connect(lambda n: n == "missed_calls" and
                              self.buttons["recents"].set_badge(state.missed_calls))
        state.changed.connect(lambda n: n == "unread_messages" and
                              self.buttons["messages"].set_badge(state.unread_messages))

    def _add(self, key, text, ic, sc) -> NavButton:
        b = NavButton(key, text, ic, sc)
        b.clicked.connect(lambda _=False, k=key: self.navigate.emit(k))
        self.group.addButton(b)
        self.buttons[key] = b
        return b

    def select(self, key: str):
        b = self.buttons.get(key)
        if b:
            b.setChecked(True)
        else:
            self.group.setExclusive(False)
            for x in self.buttons.values():
                x.setChecked(False)
            self.group.setExclusive(True)

    # Width: grows with GNOME's text size, and can be dragged wider or narrower.
    MIN_W, MAX_W = 180, 440

    def full_width(self) -> int:
        from ui.design.typescale import fs
        w = self.dragged_w or fs(FULL_W)
        return max(self.MIN_W, min(self.MAX_W, w))

    def set_dragged_width(self, w: int):
        self.dragged_w = max(self.MIN_W, min(self.MAX_W, int(w))) if w else 0
        if not self._compact:
            self.setFixedWidth(self.full_width())

    def retheme(self, _p=None):
        """GNOME's text size may have changed: follow it unless dragged."""
        if not self._compact:
            self.setFixedWidth(self.full_width())

    def set_compact(self, compact: bool):
        self._compact = compact
        self.setFixedWidth(RAIL_W if compact else self.full_width())
        m = (8, 12, 8, 12) if compact else (12, 14, 12, 14)
        self.layout().setContentsMargins(*m)
        for b in self.buttons.values():
            b.set_compact(compact)
        self.card.set_compact(compact)
        self.callbar.set_compact(compact)


class SidebarEdge(QWidget):
    """The sidebar's right edge: drag it to make the sidebar wider or narrower.
    Double-click goes back to the size that follows GNOME's text size."""
    resized = pyqtSignal(int)        # new width when the drag ends; 0 = automatic

    def __init__(self, sidebar: "Sidebar", parent=None):
        super().__init__(parent)
        self.sidebar = sidebar
        self.setFixedWidth(6)
        self.setCursor(Qt.CursorShape.SplitHCursor)
        self.setToolTip("Drag to resize · double-click to reset")
        self._dragging = False

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and not self.sidebar._compact:
            self._dragging = True

    def mouseMoveEvent(self, e):
        if self._dragging:
            x = int(e.globalPosition().x()) - self.sidebar.mapToGlobal(self.sidebar.rect().topLeft()).x()
            self.sidebar.set_dragged_width(x)

    def mouseReleaseEvent(self, e):
        if self._dragging:
            self._dragging = False
            self.resized.emit(self.sidebar.dragged_w)

    def mouseDoubleClickEvent(self, e):
        self.sidebar.set_dragged_width(0)
        self.resized.emit(0)
