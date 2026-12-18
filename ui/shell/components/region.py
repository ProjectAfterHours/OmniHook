"""Country/region picker for dialling.

Shows the configured region ("US +1"). When the typed number carries its own
country code ("+44 …"), the button shows that country instead, dimmed, with a
tooltip — the region setting never overrides an explicit international code.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Optional

import phonenumbers
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QListWidget, QListWidgetItem, QMenu, QPushButton, QVBoxLayout, QWidget, QWidgetAction,
)

from core import dialing
from ui.design import icons
from ui.shell.widgets import SearchField, palette, polish


@lru_cache(maxsize=1)
def _choices():
    return dialing.region_choices()


def detected_region(raw: str) -> Optional[str]:
    """Region of an explicit +CC in what was typed, if any."""
    cleaned = dialing.clean(raw)
    if not cleaned.startswith("+") or len(cleaned) < 3:
        return None
    try:
        n = phonenumbers.parse(cleaned, None)
    except phonenumbers.NumberParseException:
        return None
    r = phonenumbers.region_code_for_number(n)
    if r and r != "ZZ":
        return r
    regions = phonenumbers.region_codes_for_country_code(n.country_code)
    return regions[0] if regions else None


def region_text(region: str) -> str:
    if not region:
        return "Region"
    return f"{region} +{phonenumbers.country_code_for_region(region)}"


class RegionButton(QPushButton):
    region_selected = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("kind", "region")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName("Dialling country or region")
        self._region = ""
        self._detected: Optional[str] = None
        self.clicked.connect(self._open)
        self.retheme(palette())
        self._update()

    def retheme(self, p):
        self.setIcon(icons.icon("chevron-down", p.text_muted, 14))
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)

    def set_region(self, region: str):
        self._region = region or ""
        self._update()

    def set_detected(self, region: Optional[str]):
        if region == self._region:
            region = None
        if region != self._detected:
            self._detected = region
            self._update()

    def _update(self):
        shown = self._detected or self._region
        self.setText(region_text(shown))
        self.setProperty("detected", bool(self._detected))
        polish(self)
        name = dict((c, n) for c, n, _ in _choices()).get(shown, "")
        if self._detected:
            self.setToolTip(f"{name}: from the country code you typed. "
                            f"Your region ({region_text(self._region)}) is not applied.")
        elif self._region:
            self.setToolTip(f"Dialling region: {name}. Numbers without a country code "
                            f"are dialled as {name} numbers. Click to change.")
        else:
            self.setToolTip("Choose your country or region so local numbers are dialled correctly")

    def _open(self):
        menu = QMenu(self)
        box = QWidget()
        v = QVBoxLayout(box)
        v.setContentsMargins(6, 6, 6, 6)
        v.setSpacing(6)
        search = SearchField("Search countries")
        lst = QListWidget()
        lst.setMinimumSize(280, 300)
        lst.setAccessibleName("Countries and regions")
        for code, name, cc in _choices():
            it = QListWidgetItem(f"{name}   +{cc}")
            it.setData(Qt.ItemDataRole.UserRole, code)
            it.setData(Qt.ItemDataRole.UserRole + 1, f"{name} {code} +{cc} {cc}".casefold())
            lst.addItem(it)
            if code == self._region:
                lst.setCurrentItem(it)

        def filt(text):
            q = text.casefold().strip()
            first = None
            for i in range(lst.count()):
                it = lst.item(i)
                hide = bool(q) and q not in it.data(Qt.ItemDataRole.UserRole + 1)
                it.setHidden(hide)
                if not hide and first is None:
                    first = it
            if q and first is not None:
                lst.setCurrentItem(first)

        def choose(it):
            if it is None:
                return
            menu.close()
            code = it.data(Qt.ItemDataRole.UserRole)
            if code != self._region:
                self.region_selected.emit(code)

        search.textChanged.connect(filt)
        search.returnPressed.connect(lambda: choose(lst.currentItem()))
        lst.itemActivated.connect(choose)
        lst.itemClicked.connect(choose)
        v.addWidget(search)
        v.addWidget(lst)
        wa = QWidgetAction(menu)
        wa.setDefaultWidget(box)
        menu.addAction(wa)
        if lst.currentItem():
            lst.scrollToItem(lst.currentItem(), QListWidget.ScrollHint.PositionAtCenter)
        search.setFocus()
        menu.exec(self.mapToGlobal(self.rect().bottomLeft()))
