"""Favorites: one-click calling for the people you call most."""
from __future__ import annotations

from PyQt6.QtCore import QPoint, QRect, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import (
    QFrame, QLayout, QMenu, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget,
    QWidgetItem,
)

from core.services import people
from core.services.suggest import preferred_number
from ui.design.typescale import fs
from ui.shell.context import ShellContext
from ui.shell.widgets import Avatar, EmptyState, PageHeader, label, page_layout


class FlowLayout(QLayout):
    def __init__(self, parent=None, spacing: int = 14):
        super().__init__(parent)
        self._items: list = []
        self.setSpacing(spacing)
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w):
        return self._do(QRect(0, 0, w, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        s = QSize()
        for it in self._items:
            s = s.expandedTo(it.minimumSize())
        return s

    def _do(self, rect, test):
        x, y, line = rect.x(), rect.y(), 0
        sp = self.spacing()
        for it in self._items:
            hint = it.sizeHint()
            if x + hint.width() > rect.right() + 1 and line > 0:
                x = rect.x()
                y += line + sp
                line = 0
            if not test:
                it.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + sp
            line = max(line, hint.height())
        return y + line - rect.y()


class FavoriteCard(QFrame):
    clicked = pyqtSignal()

    def __init__(self, contact, ctx: ShellContext, parent=None, number: str = ""):
        """A contact, or (contact None) a starred number that isn't a contact."""
        super().__init__(parent)
        self.contact = contact
        self.ctx = ctx
        self.setProperty("card", True)
        self.setFixedSize(fs(150), fs(168))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.number = preferred_number(contact, ctx.state.region) if contact else number
        name = (contact.effective_name if contact else "") or ctx.fmt(self.number)
        self.setToolTip(f"Call {name}")
        self.setAccessibleName(f"Call {name}")
        v = QVBoxLayout(self)
        v.setContentsMargins(10, 18, 10, 14)
        v.setSpacing(6)
        av = Avatar(72)
        if contact:
            av.set(contact.effective_name, people.photo_for(contact), contact.phone_uid or name)
        else:
            av.set("", None, self.number)
        v.addWidget(av, 0, Qt.AlignmentFlag.AlignHCenter)
        n = label(name, "title")
        n.setAlignment(Qt.AlignmentFlag.AlignCenter)
        n.setWordWrap(False)
        fm = n.fontMetrics()
        n.setText(fm.elidedText(name, Qt.TextElideMode.ElideRight, fs(130)))
        v.addWidget(n)
        if contact:
            num = label(ctx.fmt(self.number), "caption")
            num.setAlignment(Qt.AlignmentFlag.AlignCenter)
            v.addWidget(num)
        else:
            self.add_btn = QPushButton("Add to contacts")
            self.add_btn.setProperty("kind", "ghost")
            self.add_btn.setStyleSheet(f"padding: 2px 8px; font-size: {fs(12)}px;")
            self.add_btn.setToolTip("Save this number as a contact in OmniHook")
            self.add_btn.clicked.connect(lambda: ctx.command("add_contact", self.number))
            v.addWidget(self.add_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(e)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit()
            return
        super().keyPressEvent(e)

    def _menu(self, pos):
        m = QMenu(self)
        m.addAction("Call", self.clicked.emit)
        m.addAction("Copy number",
                    lambda: QGuiApplication.clipboard().setText(self.number))
        if self.contact:
            m.addAction("Remove from favorites",
                        lambda: self.ctx.contacts.toggle_favorite(self.contact.id))
        else:
            m.addAction("Add to contacts…", lambda: self.ctx.command("add_contact", self.number))
            m.addAction("Remove from favorites",
                        lambda: self.ctx.contacts.toggle_favorite_number(self.number))
        m.exec(self.mapToGlobal(pos))


class FavoritesPage(QWidget):
    def __init__(self, ctx: ShellContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        v = page_layout(self)
        v.addWidget(PageHeader("Favorites"))
        self._stack = QStackedWidget()
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._grid_host = QWidget()
        self._flow = FlowLayout(self._grid_host)
        self._scroll.setWidget(self._grid_host)
        self._empty = EmptyState(
            "star", "No favorites yet",
            "Star a contact, or a number in Recents, to keep it here for one-click calling.", "Go to Contacts")
        self._empty.action.connect(lambda: ctx.command("navigate", "contacts"))
        self._stack.addWidget(self._scroll)
        self._stack.addWidget(self._empty)
        v.addWidget(self._stack, 1)
        ctx.state.contacts_changed.connect(self.refresh)
        self.refresh()

    def refresh(self):
        while self._flow.count():
            it = self._flow.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        numbers = self.ctx.contacts.favorite_numbers()      # first: may move some to contacts
        favs = sorted(self.ctx.contacts.favorites(), key=people.sort_key)
        cards = [FavoriteCard(c, self.ctx) for c in favs] + \
                [FavoriteCard(None, self.ctx, number=n) for n in numbers]
        for card in cards:
            card.clicked.connect(lambda card=card: self.ctx.dial(card.number))
            self._flow.addWidget(card)
        self._stack.setCurrentWidget(self._scroll if cards else self._empty)
