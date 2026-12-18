"""Contacts: searchable list, detail pane, click-to-call."""
from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QGuiApplication
from PyQt6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog,
    QLineEdit, QMenu, QMessageBox, QPushButton, QStackedWidget, QVBoxLayout, QWidget,
)

from contacts.models import Contact
from core.services import history, people
from core.services.contacts import matches
from ui.shell.context import ShellContext
from ui.shell.lists import RowList
from ui.design import icons
from ui.shell.widgets import (
    Avatar, EmptyState, IconButton, PageHeader, SearchField, hline, label, page_layout, palette,
)

WIDE = 700


def contact_row(c: Contact, ctx: ShellContext, star: bool = True) -> dict:
    return {
        "kind": "item", "id": c.id, "title": c.effective_name or ctx.fmt(c.phone_number),
        "subtitle": ctx.fmt(c.phone_number), "name": c.effective_name,
        "photo": people.photo_for(c), "key": c.phone_uid or c.effective_name,
        "number": c.phone_number, "star": c.is_favorite if star else None, "payload": c,
    }


class ContactDetail(QWidget):
    back = pyqtSignal()

    def __init__(self, ctx: ShellContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.contact: Optional[Contact] = None
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 8, 8, 8)
        v.setSpacing(14)

        top = QHBoxLayout()
        self._back = IconButton("chevron-left", "Back to contacts")
        self._back.clicked.connect(self.back)
        top.addWidget(self._back)
        top.addStretch(1)
        self._fav = IconButton("star", "Add to favorites", checked_icon="star-filled",
                               checked_role="warning")
        self._fav.setCheckable(True)
        self._fav.clicked.connect(self._toggle_fav)
        self._more = IconButton("edit", "Edit contact")
        self._more.clicked.connect(self._menu)
        top.addWidget(self._fav)
        top.addWidget(self._more)
        v.addLayout(top)

        self._avatar = Avatar(88)
        v.addWidget(self._avatar, 0, Qt.AlignmentFlag.AlignHCenter)
        self._name = label("", "heading")
        self._name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._name.setWordWrap(True)
        self._name.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        v.addWidget(self._name)
        self._number = label("", "muted")
        self._number.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._number.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        v.addWidget(self._number)

        actions = QHBoxLayout()
        actions.addStretch(1)
        self._call = QPushButton("  Call")
        self._call.setProperty("kind", "success")
        self._call.setMinimumWidth(140)
        self._call.clicked.connect(lambda: self.contact and ctx.dial(self.contact.phone_number))
        self._copy = QPushButton("Copy number")
        self._copy.clicked.connect(self._copy_number)
        actions.addWidget(self._call)
        actions.addWidget(self._copy)
        actions.addStretch(1)
        v.addLayout(actions)

        v.addSpacing(6)
        v.addWidget(hline())
        v.addWidget(label("RECENT CALLS", "section"))
        self._history = RowList(show_call=False)
        self._history.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        v.addWidget(self._history, 1)
        self._no_history = label("No calls with this contact yet.", "muted")
        v.addWidget(self._no_history)
        self.retheme(None)

    def retheme(self, _p):
        self._call.setIcon(icons.icon("phone-filled", palette().on_solid, 16))

    def set_compact(self, compact: bool):
        self._back.setVisible(compact)

    def show_contact(self, c: Optional[Contact]):
        self.contact = c
        if not c:
            return
        self._avatar.set(c.effective_name, people.photo_for(c), c.phone_uid or c.effective_name)
        self._name.setText(c.effective_name or self.ctx.fmt(c.phone_number))
        self._number.setText(self.ctx.fmt(c.phone_number))
        self._fav.blockSignals(True)
        self._fav.setChecked(bool(c.is_favorite))
        self._fav.blockSignals(False)
        self._fav.retheme(palette())
        self._fav.setToolTip("Remove from favorites" if c.is_favorite else "Add to favorites")
        rows = []
        for item in history.build_recents(self.ctx.contacts.history(c, 12),
                                          resolve=lambda e: None, fmt_number=self.ctx.fmt):
            rows.append(_history_row(item))
        self._history.set_rows(rows)
        self._history.setVisible(bool(rows))
        self._no_history.setVisible(not rows)

    def _toggle_fav(self):
        if self.contact:
            self.ctx.contacts.toggle_favorite(self.contact.id)

    def _copy_number(self):
        if self.contact:
            QGuiApplication.clipboard().setText(self.contact.phone_number)

    def _menu(self):
        if not self.contact:
            return
        m = QMenu(self)
        m.addAction("Rename…", self._rename)
        m.addAction("Change photo…", self._photo)
        if self.contact.custom_name:
            m.addAction("Restore phone's name", lambda: self.ctx.contacts.rename(self.contact.id, None))
        m.addSeparator()
        m.addAction("Delete contact…", self._delete)
        m.exec(self._more.mapToGlobal(self._more.rect().bottomLeft()))

    def _rename(self):
        name, ok = QInputDialog.getText(self, "Rename contact", "Name",
                                        text=self.contact.effective_name)
        if ok:
            self.ctx.contacts.rename(self.contact.id, name)

    def _photo(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a photo", "",
                                              "Images (*.png *.jpg *.jpeg *.webp *.bmp)")
        if path:
            with open(path, "rb") as f:
                self.ctx.contacts.set_photo(self.contact.id, f.read())

    def _delete(self):
        name = self.contact.effective_name
        r = QMessageBox.question(
            self, "Delete contact",
            f"Delete {name} from HandsFree?\n\nThis removes the local copy only. "
            "It will come back on the next sync if it is still on your phone.")
        if r == QMessageBox.StandardButton.Yes:
            self.ctx.contacts.delete(self.contact.id)
            self.contact = None
            self.back.emit()


def _history_row(item) -> dict:
    d = item.entry.direction
    icon = {"incoming": "phone-incoming", "outgoing": "phone-outgoing",
            "missed": "phone-missed"}.get(d, "phone")
    when = f"{item.group}, {item.time_label}" if item.group not in ("Today",) else item.time_label
    return {
        "kind": "item", "id": item.entry.id, "title": d.capitalize(),
        "title_role": "danger" if d == "missed" else "",
        "subtitle": when, "glyph": icon, "icon_role": "danger" if d == "missed" else "text_muted",
        "name": item.name, "photo": None, "key": item.name, "number": item.entry.number,
        "trailing": item.duration_label, "payload": item,
    }


class AddContactDialog(QDialog):
    def __init__(self, parent=None, number: str = ""):
        super().__init__(parent)
        self.setWindowTitle("New contact")
        self.setMinimumWidth(380)
        f = QFormLayout(self)
        f.setSpacing(12)
        self.name = QLineEdit()
        self.number = QLineEdit(number)
        f.addRow("Name", self.name)
        f.addRow("Number", self.number)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    def _ok(self):
        if self.name.text().strip() and self.number.text().strip():
            self.accept()


class ContactsPage(QWidget):
    def __init__(self, ctx: ShellContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._all: list[Contact] = []
        v = page_layout(self)

        head = PageHeader("Contacts")
        self._count = label("", "chip")
        head.row.insertWidget(1, self._count)
        self._sync = IconButton("refresh", "Sync contacts from phone", kind="ghost", text=" Sync")
        self._sync.clicked.connect(lambda: ctx.command("sync"))
        add = IconButton("plus", "New contact", kind="ghost", text=" New")
        add.clicked.connect(self.add_contact)
        head.row.addWidget(self._sync)
        head.row.addWidget(add)
        v.addWidget(head)

        self.search = SearchField("Search names and numbers")
        self.search.textChanged.connect(lambda _: self._debounce.start())
        self.search.returnPressed.connect(self._call_first)
        v.addWidget(self.search)
        self._debounce = QTimer(self, singleShot=True, interval=120)
        self._debounce.timeout.connect(self._apply_filter)

        body = QHBoxLayout()
        body.setSpacing(0)
        self._left = QStackedWidget()
        self.list = RowList()
        self.list.activated_row.connect(lambda r: ctx.dial(r["number"]))
        self.list.delegate.call_clicked.connect(lambda r: ctx.dial(r["number"]))
        self.list.delegate.star_clicked.connect(lambda r: ctx.contacts.toggle_favorite(r["id"]))
        self.list.selected_row.connect(self._on_selected)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._context_menu)
        self._empty = EmptyState("users", "No contacts yet",
                                 "Contacts sync from your phone when it connects.", "Sync now")
        self._empty.action.connect(lambda: ctx.command("sync"))
        self._left.addWidget(self.list)
        self._left.addWidget(self._empty)
        body.addWidget(self._left, 5)

        self.detail = ContactDetail(ctx)
        self.detail.back.connect(self._close_detail)
        self.detail.setMinimumWidth(300)
        self.detail.setMaximumWidth(420)
        body.addWidget(self.detail, 4)
        v.addLayout(body, 1)

        ctx.state.contacts_changed.connect(self.refresh)
        ctx.state.calls_changed.connect(self._refresh_detail)
        ctx.state.changed.connect(self._on_state)
        self.refresh()

    # ── data ──
    def refresh(self):
        keep = self.list.current_row()["id"] if self.list.current_row() else None
        self._all = sorted(self.ctx.contacts.all(), key=people.sort_key)
        self._count.setText(f"{len(self._all)}")
        self._count.setVisible(bool(self._all))
        self._apply_filter(keep)
        if self.detail.contact:
            c = self.ctx.contacts.get(self.detail.contact.id)
            if c:
                self.detail.show_contact(c)
            else:
                self._close_detail()

    def _refresh_detail(self):
        if self.detail.contact and self.detail.isVisible():
            self.detail.show_contact(self.detail.contact)

    def _apply_filter(self, keep=None):
        q = self.search.text()
        region = self.ctx.state.region
        rows, letter = [], None
        shown = [c for c in self._all if matches(c, q, region)]
        for c in shown:
            sec = people.section_letter(c)
            if sec != letter and not q:
                rows.append({"kind": "header", "title": sec})
                letter = sec
            rows.append(contact_row(c, self.ctx))
        self.list.set_rows(rows, keep=keep)
        if not self._all:
            self._empty.set_text("No contacts yet",
                                 "Contacts sync from your phone when it connects.",
                                 "Sync now" if self.ctx.state.connected else "", "users")
            self._left.setCurrentWidget(self._empty)
        elif not shown:
            self._empty.set_text("No matches", f"Nothing matches “{q}”.", "", "search")
            self._left.setCurrentWidget(self._empty)
        else:
            self._left.setCurrentWidget(self.list)
        self._update_layout()

    def _call_first(self):
        row = self.list.current_row()
        if not row:
            for r in self.list.model_.rows():
                if r["kind"] == "item":
                    row = r
                    break
        if row:
            self.ctx.dial(row["number"])

    def _on_state(self, name: str):
        if name in ("region",):
            self.refresh()
        if name == "connection" and not self._all:
            self._apply_filter()
        if name == "sync":
            self._sync.setEnabled(not self.ctx.state.sync.running)

    # ── selection / responsive ──
    def _on_selected(self, row):
        if row:
            self.detail.show_contact(row["payload"])
        self._update_layout()

    def _close_detail(self):
        self.list.clearSelection()
        self.list.setCurrentIndex(self.list.model_.index(-1))
        self.detail.contact = None
        self._update_layout()

    def _update_layout(self):
        wide = self.width() >= WIDE
        has = self.detail.contact is not None
        self.detail.set_compact(not wide)
        if wide:
            self._left.setVisible(True)
            self.detail.setVisible(has)
            self.detail.setMaximumWidth(420)
        else:
            self._left.setVisible(not has)
            self.detail.setVisible(has)
            self.detail.setMaximumWidth(16777215)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._update_layout()

    def focus_search(self):
        self.search.setFocus()
        self.search.selectAll()

    def _context_menu(self, pos):
        idx = self.list.indexAt(pos)
        row = self.list.model_.rows()[idx.row()] if idx.isValid() else None
        if not row or row["kind"] != "item":
            return
        m = QMenu(self)
        m.addAction("Call", lambda: self.ctx.dial(row["number"]))
        m.addAction("Copy number", lambda: QGuiApplication.clipboard().setText(row["number"]))
        c = row["payload"]
        m.addAction("Remove from favorites" if c.is_favorite else "Add to favorites",
                    lambda: self.ctx.contacts.toggle_favorite(c.id))
        m.exec(self.list.viewport().mapToGlobal(pos))

    def add_contact(self, number: str = ""):
        dlg = AddContactDialog(self, number if isinstance(number, str) else "")
        if dlg.exec():
            self.ctx.contacts.add(dlg.name.text(), dlg.number.text())
