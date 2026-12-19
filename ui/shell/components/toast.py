"""A short message that fades out by itself ("Microphone: Studio Display").
Shown at the very bottom of the window, or just below a given widget. One per
window; a new one replaces it."""
from __future__ import annotations

from PyQt6.QtCore import QEvent, QObject, Qt, QTimer
from PyQt6.QtWidgets import QLabel, QWidget

SHOW_MS = 3500


class _Toast(QLabel):
    def __init__(self, window: QWidget):
        super().__init__(window)
        self.setObjectName("Toast")
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()
        self._timer = QTimer(self, singleShot=True, interval=SHOW_MS)
        self._timer.timeout.connect(self.hide)
        self._below = None
        window.installEventFilter(self)

    def show_text(self, text: str, below: QWidget | None = None):
        self._below = below
        self.setText(text)
        self.setAccessibleName(text)
        self._place()
        self.show()
        self.raise_()
        self._timer.start()

    def _place(self):
        win = self.parentWidget()
        width = min(360, max(160, win.width() - 32))
        self.setFixedWidth(width)
        self.adjustSize()
        x = (win.width() - width) // 2
        b = self._below
        if b is not None and b.isVisible() and b.window() is win:
            y = b.mapTo(win, b.rect().bottomLeft()).y() + 8
        else:
            y = win.height() - self.height() - 8     # over the bottom row, not the main buttons
        self.move(x, y)

    def eventFilter(self, obj: QObject, e: QEvent) -> bool:
        if e.type() == QEvent.Type.Resize and self.isVisible():
            self._place()
        return False


def show_toast(widget: QWidget, text: str, below: QWidget | None = None) -> None:
    """Show `text` briefly in the window that holds `widget`: at its bottom
    edge, or just under `below` when given."""
    win = widget.window() if widget is not None else None
    if win is None:
        return
    toast = win.findChild(_Toast, "Toast", Qt.FindChildOption.FindDirectChildrenOnly)
    if toast is None:
        toast = _Toast(win)
    toast.show_text(text, below)
