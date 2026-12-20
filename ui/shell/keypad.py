"""Telephone keypad used by the Dialer and the in-call view (DTMF)."""
from __future__ import annotations

from ui.design.typescale import fs

from PyQt6.QtCore import QTimer, Qt, pyqtSignal
from PyQt6.QtWidgets import QGridLayout, QLabel, QPushButton, QVBoxLayout, QWidget

KEYS = [("1", ""), ("2", "ABC"), ("3", "DEF"),
        ("4", "GHI"), ("5", "JKL"), ("6", "MNO"),
        ("7", "PQRS"), ("8", "TUV"), ("9", "WXYZ"),
        ("*", ""), ("0", "+"), ("#", "")]


class _Key(QPushButton):
    long_pressed = pyqtSignal()

    def __init__(self, digit: str, letters: str, size: int):
        super().__init__()
        self.digit = digit
        self.setProperty("kind", "key")
        self.setFixedSize(size, size)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAccessibleName(f"Key {digit}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addStretch(1)
        d = QLabel(digit)
        self._digit_label = d
        d.setAlignment(Qt.AlignmentFlag.AlignCenter)
        d.setStyleSheet(f"font-size: {int(size * 0.34)}px; font-weight: 400; padding: 0; margin: 0;")
        d.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay.addWidget(d)
        if letters:
            l = QLabel(letters)
            l.setProperty("role", "caption")
            l.setAlignment(Qt.AlignmentFlag.AlignCenter)
            l.setStyleSheet(f"font-size: {fs(9)}px; letter-spacing: 1px; padding: 0; margin: 0;")
            l.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            lay.addWidget(l)
        else:
            spacer = QLabel(" ")
            spacer.setStyleSheet(f"font-size: {fs(9)}px;")
            lay.addWidget(spacer)
        lay.addStretch(1)
        self._timer = QTimer(self, singleShot=True, interval=550)
        self._timer.timeout.connect(self._fire_long)
        self._long = False
        self.pressed.connect(self._start)

    def _start(self):
        self._long = False
        self._timer.start()

    def _fire_long(self):
        self._long = True
        self.long_pressed.emit()

    def was_long(self) -> bool:
        self._timer.stop()
        return self._long


class Keypad(QWidget):
    """Emits `digit` for each key; long-press 0 emits '+' when allow_plus."""
    digit = pyqtSignal(str)

    def __init__(self, key_size: int = 64, allow_plus: bool = True, parent=None):
        super().__init__(parent)
        g = QGridLayout(self)
        g.setSpacing(max(10, key_size // 4))
        g.setContentsMargins(0, 0, 0, 0)
        self._allow_plus = allow_plus
        self._keys: dict[str, _Key] = {}
        for i, (d, letters) in enumerate(KEYS):
            k = _Key(d, letters, key_size)
            k.released.connect(lambda k=k: self._released(k))
            g.addWidget(k, i // 3, i % 3, Qt.AlignmentFlag.AlignCenter)
            self._keys[d] = k
        self.key_size = 0
        self.set_key_size(key_size)

    def set_key_size(self, size: int):
        """Resize keys (the dialer shrinks them on short windows)."""
        if size == self.key_size:
            return
        self.key_size = size
        self.layout().setSpacing(max(10, size // 4))
        for k in self._keys.values():
            k.setFixedSize(size, size)
            k.setStyleSheet(f"QPushButton {{ border-radius: {size // 2}px; min-width: {size}px; "
                            f"max-width: {size}px; min-height: {size}px; max-height: {size}px; }}")
            k._digit_label.setStyleSheet(f"font-size: {int(size * 0.34)}px; font-weight: 400; "
                                         "padding: 0; margin: 0;")

    def _released(self, k: _Key):
        if k.was_long() and k.digit == "0" and self._allow_plus:
            self.digit.emit("+")
        else:
            self.digit.emit(k.digit)

    def flash(self, d: str):
        k = self._keys.get(d)
        if k:
            k.setDown(True)
            QTimer.singleShot(120, lambda: k.setDown(False))
