"""Tray icon for the new interface: symbolic glyph, state dot, missed badge."""
from __future__ import annotations

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap

from core.state import CallPhase, Connection
from ui.design import icons
from ui.tray import TrayIcon

_DOT = {"connected": "#2ec27e", "call": "#e5485d", "off": None}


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
    def __init__(self, parent=None):
        super().__init__(parent)
        self._tray.setToolTip("HandsFree")
        self._state = None
        self._refresh_icon()

    def bind_state(self, state):
        self._state = state
        state.changed.connect(lambda name: name in ("call", "connection", "missed_calls")
                              and self._sync())

    def _sync(self):
        self._missed_calls = self._state.missed_calls
        self._update_menu_state()
        self._refresh_icon()

    def _update_menu_state(self):
        super()._update_menu_state()
        st = self._state
        if st is None:
            return
        ringing = st.call.phase == CallPhase.INCOMING
        self._act_answer.setVisible(ringing)
        self._act_hangup.setText("Decline" if ringing else "Hang up")
        self._act_hangup.setVisible(st.in_call)

    def _build_menu(self):
        menu = super()._build_menu()
        menu.setStyleSheet("")            # use the application theme
        for act in menu.actions():
            if act.menu():
                act.menu().setStyleSheet("")
        self._act_unmute.setText("Ring again for incoming calls")
        self._act_mute_toggle.setText("Silence incoming calls")
        self._act_show.setText("Show HandsFree")
        return menu

    def _refresh_icon(self):
        if not hasattr(self, "_tray"):
            return
        if getattr(self, "_in_call", False):
            st = "call"
        elif getattr(self, "_connected_device", None):
            st = "connected"
        else:
            st = "off"
        self._tray.setIcon(QIcon(tray_pixmap(st, getattr(self, "_missed_calls", 0),
                                             getattr(self, "_muted", False))))
