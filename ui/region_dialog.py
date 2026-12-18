"""
Country/region picker shown on first run (and once after upgrading from a
version that shipped "359" as the default country code).

The suggestion comes from the OS locale; the user always confirms.
"""
from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QLabel, QVBoxLayout,
)

from core.dialing import region_choices


class RegionDialog(QDialog):
    def __init__(self, suggested: str = "", migrated: bool = False, parent=None):
        super().__init__(parent)
        self.setWindowTitle("HandsFree — Your country or region")
        self.setMinimumWidth(420)
        self.region: Optional[str] = None

        lay = QVBoxLayout(self)
        lay.setSpacing(12)

        intro = QLabel(
            "Choose the country or region your phone number belongs to. "
            "HandsFree uses it to understand numbers you type without a "
            "+country code (for example 555-0123 or 020 7946 0958)."
        )
        intro.setWordWrap(True)
        lay.addWidget(intro)

        if migrated:
            note = QLabel(
                "Earlier versions defaulted to Bulgaria (+359) for everyone. "
                "Please confirm or change it."
            )
            note.setWordWrap(True)
            note.setStyleSheet("color: palette(mid);")
            lay.addWidget(note)

        self._combo = QComboBox()
        self._combo.setEditable(True)               # type to search
        self._combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._combo.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self._combo.completer().setCompletionMode(
            self._combo.completer().CompletionMode.PopupCompletion)
        for code, name, cc in region_choices():
            self._combo.addItem(f"{name}  (+{cc})", code)
        idx = self._combo.findData(suggested.upper()) if suggested else -1
        self._combo.setCurrentIndex(idx if idx >= 0 else -1)
        if idx < 0:
            self._combo.setEditText("")
        lay.addWidget(self._combo)

        hint = QLabel("You can change this later in Settings.")
        hint.setStyleSheet("color: palette(mid);")
        lay.addWidget(hint)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Use this region")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Not now")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def _accept(self):
        # Resolve typed text to an entry if the user didn't pick from the list
        idx = self._combo.findText(self._combo.currentText(), Qt.MatchFlag.MatchFixedString)
        if idx < 0:
            idx = self._combo.currentIndex()
        code = self._combo.itemData(idx) if idx >= 0 else None
        if code:
            self.region = code
            self.accept()
