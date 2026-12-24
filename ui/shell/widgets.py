"""Shared building blocks for the new interface. Colours come only from the theme."""
from __future__ import annotations

from ui.design.typescale import fs

from typing import Callable, Optional

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLayout, QLineEdit, QPushButton, QSizePolicy,
    QVBoxLayout, QWidget,
)

from core.services import people
from ui.design import icons
from ui.design.tokens import LIGHT, Palette

# The live palette; ShellWindow updates it and calls retheme() on widgets.
_current: list[Palette] = [LIGHT]


def palette() -> Palette:
    return _current[0]


def set_palette(p: Palette) -> None:
    _current[0] = p


def retheme_tree(root: QWidget, p: Palette) -> None:
    for w in [root, *root.findChildren(QWidget)]:
        fn = getattr(w, "retheme", None)
        if callable(fn):
            fn(p)


def polish(w: QWidget) -> None:
    """Re-apply the stylesheet after a dynamic property change."""
    w.style().unpolish(w)
    w.style().polish(w)
    w.update()


def label(text: str = "", role: str = "", wrap: bool = False) -> QLabel:
    lb = QLabel(text)
    if role:
        lb.setProperty("role", role)
    lb.setWordWrap(wrap)
    return lb


def hline() -> QFrame:
    f = QFrame()
    f.setProperty("separator", True)
    f.setFrameShape(QFrame.Shape.NoFrame)
    return f


def clear_layout(layout: QLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().deleteLater()
        elif item.layout():
            clear_layout(item.layout())


# ── Icons on buttons ─────────────────────────────────────────────────────────

class IconButton(QPushButton):
    """Button whose icon follows the theme. color_role is a Palette field name."""

    def __init__(self, icon_name: str, tooltip: str = "", kind: str = "icon",
                 color_role: str = "text", size: int = 20, text: str = "",
                 checked_icon: Optional[str] = None, checked_role: Optional[str] = None,
                 parent=None):
        super().__init__(text, parent)
        self._icon_name, self._role, self._size = icon_name, color_role, size
        self._checked_icon = checked_icon
        self._checked_role = checked_role
        self.setProperty("kind", kind)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        if tooltip:
            self.setToolTip(tooltip)
            self.setAccessibleName(tooltip)
        self.setIconSize(QSize(size, size))
        self.toggled.connect(lambda _: self.retheme(palette()))
        self.retheme(palette())

    def set_icon(self, name: str, color_role: Optional[str] = None):
        self._icon_name = name
        if color_role:
            self._role = color_role
        self.retheme(palette())

    def retheme(self, p: Palette):
        name, role = self._icon_name, self._role
        if self.isCheckable() and self.isChecked():
            name = self._checked_icon or name
            role = self._checked_role or role
        self.setIcon(icons.icon(name, getattr(p, role), self._size))


class SearchField(QLineEdit):
    def __init__(self, placeholder: str = "Search", parent=None):
        super().__init__(parent)
        self.setPlaceholderText(placeholder)
        self.setProperty("role", "search")
        self.setClearButtonEnabled(True)
        self.setAccessibleName(placeholder)
        self._act = QAction(self)
        self.addAction(self._act, QLineEdit.ActionPosition.LeadingPosition)
        self.retheme(palette())

    def retheme(self, p: Palette):
        self._act.setIcon(icons.icon("search", p.text_muted, 16))

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape and self.text():
            self.clear()
            return
        super().keyPressEvent(e)


# ── Avatar ───────────────────────────────────────────────────────────────────

def avatar_pixmap(name: str, photo: Optional[bytes], size: int, key: str = "",
                  dpr: float = 2.0) -> QPixmap:
    px = QPixmap(int(size * dpr), int(size * dpr))
    px.fill(Qt.GlobalColor.transparent)
    px.setDevicePixelRatio(dpr)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    clip = QPainterPath()
    clip.addEllipse(QRectF(0, 0, size, size))
    img = QImage.fromData(photo) if photo else QImage()
    if not img.isNull():
        p.setClipPath(clip)
        scaled = img.scaled(int(size * dpr), int(size * dpr),
                            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                            Qt.TransformationMode.SmoothTransformation)
        sx = (scaled.width() - size * dpr) / 2
        sy = (scaled.height() - size * dpr) / 2
        p.drawImage(QRectF(0, 0, size, size), scaled,
                    QRectF(sx, sy, size * dpr, size * dpr))
    else:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(people.avatar_color(key or name)))
        p.drawEllipse(QRectF(0, 0, size, size))
        ini = people.initials(name)
        if ini == "#":
            ic = icons.pixmap("user", "#ffffff", int(size * 0.5))
            p.drawPixmap(QPointF(size * 0.25, size * 0.25), ic)
        else:
            f = QFont()
            f.setPixelSize(max(10, int(size * 0.38)))
            f.setWeight(QFont.Weight.DemiBold)
            p.setFont(f)
            p.setPen(QColor("#ffffff"))
            p.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, ini)
    p.end()
    return px


class Avatar(QLabel):
    def __init__(self, size: int = 40, parent=None):
        super().__init__(parent)
        self._size = size
        self.setFixedSize(size, size)
        self._args = ("", None, "")

    def set(self, name: str, photo: Optional[bytes] = None, key: str = ""):
        self._args = (name, photo, key)
        self.setPixmap(avatar_pixmap(name, photo, self._size, key))


# ── Phone status glyphs ──────────────────────────────────────────────────────

class SignalBars(QWidget):
    """0–5 bars; None hides."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(18, 14)
        self._level: Optional[int] = None

    def set_level(self, level: Optional[int]):
        self._level = level
        self.setVisible(level is not None)
        self.setToolTip("" if level is None else f"Signal {level}/5")
        self.update()

    def paintEvent(self, _):
        if self._level is None:
            return
        pal = palette()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        bars = 4
        lit = round(self._level * bars / 5)
        w = 3
        for i in range(bars):
            h = 4 + i * 3
            x = i * (w + 1.6) + 1
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(pal.text if i < lit else pal.outline))
            p.drawRoundedRect(QRectF(x, 14 - h, w, h), 1, 1)
        p.end()


class BatteryGlyph(QWidget):
    """Battery level (from Bluetooth), with a green bolt beside it while the
    phone is on a charger (known only through adb)."""
    BOLT_W = 9

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(24, 14)
        self._level: Optional[int] = None
        self._charging = False

    def set_level(self, level: Optional[int], charging: Optional[bool] = None):
        self._level = level
        self._charging = bool(charging) and level is not None
        self.setFixedSize(24 + (self.BOLT_W if self._charging else 0), 14)
        self.setVisible(level is not None)
        tip = "" if level is None else f"Phone battery about {level * 20}%"
        if tip and self._charging:
            tip += ", charging"
        self.setToolTip(tip)
        self.update()

    def paintEvent(self, _):
        if self._level is None:
            return
        pal = palette()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._charging:
            from PyQt6.QtCore import QPointF
            from PyQt6.QtGui import QPolygonF
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(pal.success))
            p.drawPolygon(QPolygonF([QPointF(5.2, 0.8), QPointF(0.6, 7.8), QPointF(3.6, 7.8),
                                     QPointF(2.6, 13.2), QPointF(7.4, 6.0), QPointF(4.4, 6.0)]))
            p.translate(self.BOLT_W, 0)
        p.setPen(QPen(QColor(pal.text_muted), 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(0.6, 2.6, 19, 9), 2.2, 2.2)
        p.setBrush(QColor(pal.text_muted))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(20.4, 5.2, 2, 4), 1, 1)
        frac = max(0.0, min(1.0, self._level / 5))
        col = pal.danger if self._level <= 1 and not self._charging else pal.text
        p.setBrush(QColor(col))
        p.drawRoundedRect(QRectF(2.2, 4.2, 15.8 * frac, 5.8), 1.2, 1.2)
        p.end()


class StatusDot(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(10, 10)
        self._role = "text_muted"

    def set_role(self, role: str):
        self._role = role
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(getattr(palette(), self._role)))
        p.drawEllipse(QRectF(1, 1, 8, 8))
        p.end()


# ── Layout helpers ───────────────────────────────────────────────────────────

class Card(QFrame):
    def __init__(self, title: str = "", subtitle: str = "", parent=None):
        super().__init__(parent)
        self.setProperty("card", True)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(20, 16, 20, 18)
        self.body.setSpacing(12)
        if title:
            self.body.addWidget(label(title, "title"))
        if subtitle:
            self.body.addWidget(label(subtitle, "muted", wrap=True))


def form_row(title: str, control: QWidget, hint: str = "") -> QWidget:
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(16)
    left = QVBoxLayout()
    left.setSpacing(2)
    left.addWidget(label(title))
    if hint:
        left.addWidget(label(hint, "caption", wrap=True))
    h.addLayout(left, 1)
    h.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
    return w


class EmptyState(QWidget):
    action = pyqtSignal()

    def __init__(self, icon_name: str, title: str, body: str = "", button: str = "", parent=None):
        super().__init__(parent)
        self._icon_name = icon_name
        v = QVBoxLayout(self)
        v.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.setSpacing(10)
        self._icon = QLabel()
        self._icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._title = label(title, "title")
        self._title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._body = label(body, "muted", wrap=True)
        self._body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._body.setMaximumWidth(fs(360))
        v.addWidget(self._icon)
        v.addWidget(self._title)
        v.addWidget(self._body, 0, Qt.AlignmentFlag.AlignHCenter)
        self._btn = QPushButton(button)
        self._btn.setProperty("kind", "primary")
        self._btn.clicked.connect(self.action)
        self._btn.setVisible(bool(button))
        v.addSpacing(6)
        v.addWidget(self._btn, 0, Qt.AlignmentFlag.AlignHCenter)
        self.retheme(palette())

    def resizeEvent(self, e):
        # Wrapped, centred text otherwise shrinks to a narrow column: give it
        # its full width (up to 360) whatever the window size.
        super().resizeEvent(e)
        w = max(120, min(fs(360), self.width() - 48))
        self._body.setFixedWidth(w)
        self._title.setMaximumWidth(max(120, self.width() - 32))
        self._title.setWordWrap(True)

    def set_text(self, title: str, body: str = "", button: str = "", icon_name: str = ""):
        self._title.setText(title)
        self._body.setText(body)
        self._body.setVisible(bool(body))
        self._btn.setText(button)
        self._btn.setVisible(bool(button))
        if icon_name:
            self._icon_name = icon_name
            self.retheme(palette())

    def retheme(self, p: Palette):
        self._icon.setPixmap(icons.pixmap(self._icon_name, p.text_muted, 48))


class PageHeader(QWidget):
    """Title on the left, optional controls on the right."""

    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(10)
        self.title = label(title, "heading")
        self.row.addWidget(self.title)
        self.row.addStretch(1)


def page_layout(widget: QWidget, margins=(28, 22, 28, 20), spacing: int = 16) -> QVBoxLayout:
    widget.setObjectName("Page")
    v = QVBoxLayout(widget)
    v.setContentsMargins(*margins)
    v.setSpacing(spacing)
    return v


def expanding(w: QWidget) -> QWidget:
    w.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
    return w



class Switch(QPushButton):
    """GNOME-style on/off switch (checkable, keyboard accessible)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(46, 26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setProperty("kind", "switch")

    def paintEvent(self, _):
        pal = palette()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        on = self.isChecked()
        track = QColor(pal.accent if on else pal.outline)
        if not self.isEnabled():
            track.setAlphaF(0.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(QRectF(1, 1, 44, 24), 12, 12)
        if self.hasFocus():
            p.setPen(QPen(QColor(pal.accent), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(0.5, 0.5, 45, 25), 12.5, 12.5)
            p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ffffff"))
        x = 23 if on else 3
        p.drawEllipse(QRectF(x, 3, 20, 20))
        p.end()


class LabeledSwitch(QWidget):
    """A caption and a Switch, clicking either toggles (e.g. "Compact  ◯")."""
    toggled = pyqtSignal(bool)

    def __init__(self, text: str, checked: bool = False, tip: str = "", parent=None):
        super().__init__(parent)
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        self.caption = label(text, "caption")
        self.switch = Switch()
        self.switch.setChecked(checked)
        self.switch.setAccessibleName(text)
        if tip:
            self.setToolTip(tip)
            self.switch.setToolTip(tip)
        h.addWidget(self.caption)
        h.addWidget(self.switch)
        self.caption.setCursor(Qt.CursorShape.PointingHandCursor)
        self.caption.mousePressEvent = lambda _e: self.switch.click()
        self.switch.toggled.connect(self.toggled)

    def set_checked_quietly(self, on: bool):
        self.switch.blockSignals(True)
        self.switch.setChecked(on)
        self.switch.blockSignals(False)


class Spinner(QWidget):
    """GNOME's spinner (as in libadwaita's AdwSpinner): an arc in the text
    colour that turns while its length grows and shrinks. Runs only while shown."""

    def __init__(self, size: int = 16, parent=None):
        super().__init__(parent)
        from PyQt6.QtCore import QElapsedTimer, QTimer
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._clock = QElapsedTimer()
        self._timer = QTimer(self, interval=16)
        self._timer.timeout.connect(self.update)

    def showEvent(self, e):
        super().showEvent(e)
        self._clock.start()
        self._timer.start()

    def hideEvent(self, e):
        super().hideEvent(e)
        self._timer.stop()

    def paintEvent(self, _e):
        import math
        t = (self._clock.elapsed() if self._clock.isValid() else 0) / 1000.0
        # Turns once every 1.2 s; the arc breathes between 40° and 270°.
        breathe = (1 - math.cos(t * 2 * math.pi / 1.6)) / 2
        span = 40 + 230 * breathe
        start = -(t * 300) % 360 - span * 0.5
        qp = QPainter(self)
        qp.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = max(1.5, self.width() / 8)
        col = QColor(palette().text)
        col.setAlphaF(0.85)
        pen = QPen(col, w)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        qp.setPen(pen)
        r = QRectF(w / 2, w / 2, self.width() - w, self.height() - w)
        qp.drawArc(r, int(start * 16), int(span * 16))
        qp.end()
