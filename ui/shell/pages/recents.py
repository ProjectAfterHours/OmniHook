"""Recents: call history grouped by day, with missed-call filter and call back."""
from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import QButtonGroup, QHBoxLayout, QMenu, QPushButton, QStackedWidget, QWidget

from core.services import history, people
from ui.shell.context import ShellContext
from ui.shell.lists import RowList
from ui.shell.widgets import EmptyState, PageHeader, SearchField, page_layout

_ICON = {"incoming": "phone-incoming", "outgoing": "phone-outgoing", "missed": "phone-missed"}
_LABEL = {"incoming": "Incoming", "outgoing": "Outgoing", "missed": "Missed"}


class RecentsPage(QWidget):
    def __init__(self, ctx: ShellContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._items: list = []
        self._dirty = True
        v = page_layout(self)
        head = PageHeader("Recents")
        self._chips = QButtonGroup(self)
        for i, text in enumerate(("All", "Missed")):
            b = QPushButton(text)
            b.setProperty("kind", "chip")
            b.setCheckable(True)
            b.setChecked(i == 0)
            self._chips.addButton(b, i)
            head.row.addWidget(b)
        self._chips.idClicked.connect(lambda _: self._render())
        v.addWidget(head)

        self.search = SearchField("Search recents")
        self.search.textChanged.connect(lambda _: self._render())
        v.addWidget(self.search)

        self._stack = QStackedWidget()
        self.list = RowList()
        self.list.activated_row.connect(lambda r: r["number"] and ctx.dial(r["number"]))
        self.list.delegate.call_clicked.connect(lambda r: ctx.dial(r["number"]))
        self.list.delegate.star_clicked.connect(self._star)
        self.list.delegate.add_clicked.connect(lambda r: ctx.command("add_contact", r["number"]))
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._menu)
        self._empty = EmptyState("clock", "No calls yet", "Calls you make and receive appear here.")
        self._stack.addWidget(self.list)
        self._stack.addWidget(self._empty)
        v.addWidget(self._stack, 1)

        ctx.state.calls_changed.connect(self.mark_dirty)
        ctx.state.contacts_changed.connect(self.mark_dirty)
        self._minute = QTimer(self, interval=60_000)
        self._minute.timeout.connect(self.mark_dirty)
        self._minute.start()

    def mark_dirty(self):
        self._dirty = True
        if self.isVisible():
            self.refresh()

    def showEvent(self, e):
        super().showEvent(e)
        if self._dirty:
            self.refresh()

    def refresh(self):
        self._dirty = False
        cache: dict = {}
        contacts = self.ctx.contacts

        def resolve(e):
            if e.contact_id:
                c = contacts.get(e.contact_id)
                if c:
                    return c
            if e.number not in cache:
                cache[e.number] = contacts.lookup(e.number)
            return cache[e.number]

        self._items = history.build_recents(contacts.recent_calls(), resolve, self.ctx.fmt)
        self._render()

    def _render(self):
        missed_only = self._chips.checkedId() == 1
        q = self.search.text().strip().casefold()
        rows, group = [], None
        contacts = self.ctx.contacts
        for it in self._items:
            d = it.entry.direction
            if missed_only and d != "missed":
                continue
            if q and q not in it.name.casefold() and q not in (it.entry.number or "") \
                    and q not in it.number_display.casefold():
                continue
            if it.group != group:
                rows.append({"kind": "header", "title": it.group})
                group = it.group
            sub = _LABEL.get(d, d.capitalize())
            if it.contact:
                sub += f" · {it.number_display}"
            if it.duration_label:
                sub += f" · {it.duration_label}"
            rows.append({
                "kind": "item", "id": it.entry.id, "title": it.name,
                "title_role": "danger" if d == "missed" else "",
                "subtitle": sub, "icon": _ICON.get(d, "phone"),
                "icon_role": "danger" if d == "missed" else "text_muted",
                "name": it.contact.effective_name if it.contact else "",
                "photo": people.photo_for(it.contact),
                "key": (it.contact.phone_uid if it.contact else "") or it.name,
                "number": it.entry.number, "trailing": it.time_label, "payload": it,
                # Star anyone, contact or not; a number that isn't a contact
                # can also be added as one.
                "star": (bool(it.contact.is_favorite) if it.contact
                         else contacts.is_favorite_number(it.entry.number))
                if (it.contact or it.entry.number) else None,
                "add": not it.contact and bool(it.entry.number),
            })
        self.list.set_rows(rows)
        if rows:
            self._stack.setCurrentWidget(self.list)
        else:
            if self._items:
                self._empty.set_text("Nothing here", "No calls match this filter.", "", "clock")
            else:
                self._empty.set_text("No calls yet", "Calls you make and receive appear here.", "", "clock")
            self._stack.setCurrentWidget(self._empty)

    def _star(self, row: dict):
        it = row["payload"]
        if it.contact:
            self.ctx.contacts.toggle_favorite(it.contact.id)
        elif row["number"]:
            self.ctx.contacts.toggle_favorite_number(row["number"])

    def _menu(self, pos):
        idx = self.list.indexAt(pos)
        if not idx.isValid():
            return
        row = self.list.model_.rows()[idx.row()]
        if row["kind"] != "item":
            return
        it = row["payload"]
        m = QMenu(self)
        if row["number"]:
            m.addAction("Call back", lambda: self.ctx.dial(row["number"]))
            m.addAction("Copy number", lambda: QGuiApplication.clipboard().setText(row["number"]))
        if it.contact:
            m.addAction("Open contact", lambda: self.ctx.command("open_contact", it.contact.id))
        elif row["number"]:
            m.addAction("Add to contacts…", lambda: self.ctx.command("add_contact", row["number"]))
        if row.get("star") is not None:
            m.addAction("Remove from favorites" if row["star"] else "Add to favorites",
                        lambda: self._star(row))
        m.exec(self.list.viewport().mapToGlobal(pos))
