"""
Fast, painted list for people and calls (thousands of rows, no per-row widgets).

Rows are dicts:
  {"kind": "header", "title": "A"}
  {"kind": "item", "title", "subtitle", "name", "photo", "key", "number",
   "icon"?, "icon_role"?, "title_role"?, "trailing"?, "star"?, "payload"}
"""
from __future__ import annotations

from typing import Any, Optional

from PyQt6.QtCore import (
    QAbstractListModel, QEvent, QModelIndex, QPoint, QRect, QRectF, QSize, Qt, pyqtSignal,
)
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PyQt6.QtWidgets import QAbstractItemView, QListView, QStyle, QStyledItemDelegate, QToolTip

from ui.design import icons
from ui.design.typescale import fs
from ui.shell.widgets import avatar_pixmap, palette

ROW_H = 60
HEADER_H = 30
AVATAR = 38
CALL_BTN = 34

RowRole = Qt.ItemDataRole.UserRole + 1


class RowModel(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list[dict] = []

    def set_rows(self, rows: list[dict]):
        self.beginResetModel()
        self._rows = rows
        self.endResetModel()

    def rows(self) -> list[dict]:
        return self._rows

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = self._rows[index.row()]
        if role == RowRole:
            return row
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            return " — ".join(x for x in (row.get("title"), row.get("subtitle")) if x)
        return None

    def flags(self, index):
        row = self._rows[index.row()] if index.isValid() else None
        if row and row["kind"] == "header":
            return Qt.ItemFlag.ItemIsEnabled
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable


class RowDelegate(QStyledItemDelegate):
    call_clicked = pyqtSignal(dict)
    star_clicked = pyqtSignal(dict)
    add_clicked = pyqtSignal(dict)       # "add": True rows: Add to contacts

    def __init__(self, view: QListView, show_call: bool = True):
        super().__init__(view)
        self._view = view
        self._show_call = show_call
        self._avatar_cache: dict[tuple, Any] = {}

    def clear_cache(self):
        self._avatar_cache.clear()

    def sizeHint(self, option, index):
        row = index.data(RowRole)
        return QSize(option.rect.width(), fs(HEADER_H) if row["kind"] == "header" else fs(ROW_H))

    def _call_rect(self, r: QRect) -> QRect:
        return QRect(r.right() - CALL_BTN - 10, r.center().y() - CALL_BTN // 2 + 1, CALL_BTN, CALL_BTN)

    def _star_rect(self, r: QRect) -> QRect:
        x = r.right() - CALL_BTN - 10 - (34 if self._show_call else 0)
        return QRect(x, r.center().y() - 16, 32, 32)

    def _add_rect(self, r: QRect, row: dict, lit: bool) -> QRect:
        """Left of the star (which moves left of the call button when lit)."""
        if row.get("star") is not None:
            sr = self._star_rect(r) if (self._show_call and lit) else QRect(r.right() - 44, r.center().y() - 16, 32, 32)
            return QRect(sr.left() - 34, sr.top(), 32, 32)
        return QRect(r.right() - CALL_BTN - 10 - (34 if self._show_call and lit else 0), r.center().y() - 16, 32, 32)

    def paint(self, p: QPainter, option, index):
        row = index.data(RowRole)
        pal = palette()
        r = option.rect
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if row["kind"] == "header":
            f = QFont(option.font)
            f.setPixelSize(fs(12))
            f.setWeight(QFont.Weight.Bold)
            p.setFont(f)
            p.setPen(QColor(pal.text_muted))
            p.drawText(r.adjusted(14, 8, -8, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       row["title"].upper())
            p.restore()
            return

        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        bg = pal.accent_soft if selected else (pal.hover if hover else None)
        if bg:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(bg))
            p.drawRoundedRect(QRectF(r.adjusted(2, 1, -2, -1)), 10, 10)

        ay = r.top() + (r.height() - AVATAR) // 2
        if row.get("glyph"):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(pal.surface_alt))
            p.drawEllipse(QRectF(r.left() + 12, ay, AVATAR, AVATAR))
            ic = icons.pixmap(row["glyph"], getattr(pal, row.get("icon_role") or "text_muted"), 18)
            p.drawPixmap(r.left() + 12 + (AVATAR - 18) // 2, ay + (AVATAR - 18) // 2, ic)
        else:
            key = (row.get("name"), row.get("key"), bool(row.get("photo")), id(row.get("photo")))
            px = self._avatar_cache.get(key)
            if px is None:
                px = avatar_pixmap(row.get("name", ""), row.get("photo"), AVATAR, row.get("key", ""))
                self._avatar_cache[key] = px
            p.drawPixmap(r.left() + 12, ay, px)

        right_reserved = 12
        if self._show_call and (hover or selected):
            right_reserved += CALL_BTN + 8
        if row.get("star") is not None:
            right_reserved += 34
        if row.get("add") and (hover or selected):
            right_reserved += 34
        trailing = row.get("trailing", "")
        f_small = QFont(option.font)
        f_small.setPixelSize(fs(12))
        tw = QFontMetrics(f_small).horizontalAdvance(trailing) + 12 if trailing else 0

        x = r.left() + 12 + AVATAR + 12
        text_w = r.right() - right_reserved - tw - x

        # title
        f_title = QFont(option.font)
        f_title.setPixelSize(fs(14))
        f_title.setWeight(QFont.Weight.DemiBold if selected else QFont.Weight.Medium)
        p.setFont(f_title)
        p.setPen(QColor(getattr(pal, row.get("title_role") or "text")))
        fm = QFontMetrics(f_title)
        title = fm.elidedText(row.get("title", ""), Qt.TextElideMode.ElideRight, max(20, text_w))
        sub = row.get("subtitle", "")
        fms = QFontMetrics(f_small)
        gap = 3
        block = fm.height() + (gap + fms.height() if sub else 0)
        ty = r.top() + (r.height() - block) // 2
        sy = ty + fm.height() + gap
        p.drawText(QRect(x, ty, text_w, fm.height() + 2), Qt.AlignmentFlag.AlignLeft, title)

        # subtitle with optional leading icon
        if sub:
            p.setFont(f_small)
            sx = x
            if row.get("icon"):
                isz = fs(14)
                ic = icons.pixmap(row["icon"], getattr(pal, row.get("icon_role") or "text_muted"), isz)
                p.drawPixmap(sx, sy + (fms.height() - isz) // 2, ic)
                sx += isz + 5
            p.setPen(QColor(pal.text_muted))
            p.drawText(QRect(sx, sy, text_w - (sx - x), fms.height() + 2),
                       Qt.AlignmentFlag.AlignLeft,
                       fms.elidedText(sub, Qt.TextElideMode.ElideRight, max(20, text_w - (sx - x))))

        # trailing text (time)
        if trailing:
            p.setFont(f_small)
            p.setPen(QColor(pal.text_muted))
            p.drawText(QRect(r.right() - right_reserved - tw, r.top(), tw, r.height()),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, trailing)

        # favourite star
        if row.get("star") is not None:
            sr = self._star_rect(r) if (self._show_call and (hover or selected)) else \
                QRect(r.right() - 44, r.center().y() - 16, 32, 32)
            fav = bool(row["star"])
            if fav or hover or selected:
                ic = icons.pixmap("star-filled" if fav else "star",
                                  pal.star if fav else pal.text_muted, 18)
                p.drawPixmap(sr.left() + 7, sr.top() + 7, ic)

        # add to contacts
        if row.get("add") and (hover or selected):
            ar = self._add_rect(r, row, True)
            ic = icons.pixmap("user-plus", pal.text_muted, 18)
            p.drawPixmap(ar.left() + 7, ar.top() + 7, ic)

        # call button
        if self._show_call and (hover or selected) and row.get("number"):
            cr = self._call_rect(r)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(pal.success_solid))
            p.drawEllipse(QRectF(cr))
            ic = icons.pixmap("phone-filled", pal.on_solid, 16)
            p.drawPixmap(cr.left() + (CALL_BTN - 16) // 2, cr.top() + (CALL_BTN - 16) // 2, ic)
        p.restore()

    def helpEvent(self, event, view, option, index):
        """Tooltips for the row's buttons."""
        row = index.data(RowRole)
        if row and row["kind"] == "item" and event.type() == QEvent.Type.ToolTip:
            pos = event.pos()
            tip = ""
            if self._show_call and row.get("number") and self._call_rect(option.rect).contains(pos):
                tip = "Call"
            elif row.get("add") and self._add_rect(option.rect, row, True).contains(pos):
                tip = "Add to contacts"
            elif row.get("star") is not None:
                sr = self._star_rect(option.rect) if self._show_call else \
                    QRect(option.rect.right() - 44, option.rect.center().y() - 16, 32, 32)
                if sr.contains(pos):
                    tip = "Remove from favorites" if row["star"] else "Add to favorites"
            if tip:
                QToolTip.showText(event.globalPos(), tip, view)
                return True
        return super().helpEvent(event, view, option, index)

    def editorEvent(self, event, model, option, index):
        row = index.data(RowRole)
        if row and row["kind"] == "item" and event.type() == QEvent.Type.MouseButtonRelease:
            pos = event.position().toPoint()
            if self._show_call and row.get("number") and self._call_rect(option.rect).contains(pos):
                self.call_clicked.emit(row)
                return True
            if row.get("add") and self._add_rect(option.rect, row, True).contains(pos):
                self.add_clicked.emit(row)
                return True
            if row.get("star") is not None:
                sr = self._star_rect(option.rect) if self._show_call else \
                    QRect(option.rect.right() - 44, option.rect.center().y() - 16, 32, 32)
                if sr.contains(pos):
                    self.star_clicked.emit(row)
                    return True
        return super().editorEvent(event, model, option, index)


class RowList(QListView):
    """List view with keyboard activation (Enter = call) and hover tracking."""
    activated_row = pyqtSignal(dict)     # double-click / Enter
    selected_row = pyqtSignal(object)    # dict or None

    def retheme(self, _p=None):
        """Theme or GNOME text size changed: new row heights, redraw."""
        self.delegate.clear_cache()
        self.doItemsLayout()
        self.viewport().update()

    def __init__(self, show_call: bool = True, parent=None):
        super().__init__(parent)
        self.model_ = RowModel(self)
        self.setModel(self.model_)
        self.delegate = RowDelegate(self, show_call)
        self.setItemDelegate(self.delegate)
        self.setMouseTracking(True)
        self.setUniformItemSizes(False)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.doubleClicked.connect(lambda i: self._activate(i))
        self.selectionModel().currentChanged.connect(self._on_current)

    def set_rows(self, rows: list[dict], keep: Optional[Any] = None):
        self.delegate.clear_cache()
        self.model_.set_rows(rows)
        if keep is not None:
            for i, r in enumerate(rows):
                if r.get("id") == keep:
                    self.setCurrentIndex(self.model_.index(i))
                    break

    def current_row(self) -> Optional[dict]:
        i = self.currentIndex()
        return i.data(RowRole) if i.isValid() else None

    def _on_current(self, cur, _prev):
        row = cur.data(RowRole) if cur.isValid() else None
        self.selected_row.emit(row if row and row["kind"] == "item" else None)

    def _activate(self, index):
        row = index.data(RowRole)
        if row and row["kind"] == "item":
            self.activated_row.emit(row)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.currentIndex().isValid():
            self._activate(self.currentIndex())
            return
        if e.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            # skip header rows
            step = -1 if e.key() == Qt.Key.Key_Up else 1
            i = self.currentIndex().row() if self.currentIndex().isValid() else -1
            rows = self.model_.rows()
            j = i + step
            while 0 <= j < len(rows) and rows[j]["kind"] == "header":
                j += step
            if 0 <= j < len(rows):
                self.setCurrentIndex(self.model_.index(j))
            return
        super().keyPressEvent(e)

    def leaveEvent(self, e):
        self.viewport().update()
        super().leaveEvent(e)
