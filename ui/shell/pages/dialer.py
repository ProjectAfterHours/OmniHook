"""Dialer: formatted entry, keypad, live preview of what will be dialled."""
from __future__ import annotations

import re

import phonenumbers
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QLineEdit, QPushButton, QVBoxLayout, QWidget

from core import dialing
from core.services import people
from ui.design import icons
from ui.shell.context import ShellContext
from ui.shell.keypad import Keypad
from ui.shell.widgets import Avatar, IconButton, PageHeader, label, page_layout, palette

# Digits, dial symbols, keypad letters (1-800-GO-CISCO) and the separators
# people type between letter groups.
_ALLOWED = re.compile(r"[^0-9A-Za-z+*#,; \-().]")
_SEPS = re.compile(r"[ \-().]")


def normalise_input(text: str) -> str:
    """Keep letters and separators only when the number spells something."""
    text = _ALLOWED.sub("", text or "")
    if dialing.has_letters(text):
        return text.upper()
    return _SEPS.sub("", text)


def as_you_type(raw: str, region: str) -> str:
    """Format partial input for display; letters, service codes and no-region are left alone."""
    if not raw or not region or dialing.has_letters(raw) or any(c in raw for c in "*#,;"):
        return raw
    try:
        f = phonenumbers.AsYouTypeFormatter(region)
        out = ""
        for ch in raw:
            out = f.input_digit(ch)
        return out
    except Exception:
        return raw


def dial_hint(raw: str, region: str) -> str:
    if not raw:
        return ""
    plan = dialing.prepare_dial(raw, region)
    if plan.kind == "emergency":
        return "Emergency number: dialled exactly as typed"
    if plan.kind == "service":
        return "Service code: sent to your phone as typed"
    if plan.kind == "short":
        return "Short code: dialled as typed"
    if not region:
        return "Dialled as typed. Set your country in Settings to format numbers."
    if plan.kind in ("e164", "international") and plan.number.startswith("+"):
        return f"Will dial {dialing.format_for_display(plan.number, None)}"
    if dialing.has_letters(raw):
        return f"Will dial {plan.number} (letters as keypad digits)"
    return "Dialled as typed"


class DialerPage(QWidget):
    def __init__(self, ctx: ShellContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._raw = ""
        v = page_layout(self)
        v.addWidget(PageHeader("Dialer"))
        v.addStretch(1)

        col = QVBoxLayout()
        col.setSpacing(10)
        col.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        # contact match chip
        self._match = QWidget()
        mh = QHBoxLayout(self._match)
        mh.setContentsMargins(0, 0, 0, 0)
        mh.setSpacing(8)
        mh.addStretch(1)
        self._match_avatar = Avatar(24)
        self._match_name = label("", "muted")
        mh.addWidget(self._match_avatar)
        mh.addWidget(self._match_name)
        mh.addStretch(1)
        self._match.setFixedHeight(28)
        col.addWidget(self._match)

        row = QHBoxLayout()
        row.setSpacing(6)
        row.addSpacing(40)
        self.field = QLineEdit()
        self.field.setProperty("role", "dial")
        self.field.setPlaceholderText("Enter a number or 1-800-NAME")
        self.field.setAccessibleName("Number to dial")
        self.field.setMinimumWidth(280)
        self.field.textEdited.connect(self._on_edited)
        self.field.returnPressed.connect(self.call)
        row.addWidget(self.field, 1)
        self._back = IconButton("backspace", "Delete (hold to clear)", color_role="text_muted", size=22)
        self._back.setAutoRepeat(True)
        self._back.setAutoRepeatDelay(500)
        self._back.clicked.connect(self._backspace)
        row.addWidget(self._back)
        col.addLayout(row)

        self._hint = label("", "caption")
        self._hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hint.setFixedHeight(20)
        col.addWidget(self._hint)
        col.addSpacing(8)

        self.keypad = Keypad(64)
        self.keypad.digit.connect(self._append)
        col.addWidget(self.keypad, 0, Qt.AlignmentFlag.AlignHCenter)
        col.addSpacing(14)

        self._call = QPushButton()
        self._call.setProperty("kind", "call")
        self._call.setProperty("tone", "success")
        self._call.setToolTip("Call (Enter)")
        self._call.setAccessibleName("Call")
        self._call.setCursor(Qt.CursorShape.PointingHandCursor)
        self._call.clicked.connect(self.call)
        col.addWidget(self._call, 0, Qt.AlignmentFlag.AlignHCenter)

        self._status = label("", "caption")
        self._status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        col.addWidget(self._status)

        v.addLayout(col)
        v.addStretch(2)
        ctx.state.changed.connect(self._on_state)
        self._refresh()
        self.retheme(palette())

    def retheme(self, p):
        from PyQt6.QtCore import QSize
        self._call.setIcon(icons.icon("phone-filled", p.on_solid, 24))
        self._call.setIconSize(QSize(24, 24))

    # ── input ──
    def _on_edited(self, text: str):
        self._raw = normalise_input(text)
        self._refresh(keep_cursor=True)

    def _append(self, d: str):
        self._raw = normalise_input(self._raw + d)
        self._refresh()
        self.field.setFocus()

    def _backspace(self):
        self._raw = self._raw[:-1]
        self._refresh()

    def set_number(self, number: str):
        self._raw = normalise_input(number)
        self._refresh()

    def _refresh(self, keep_cursor: bool = False):
        region = self.ctx.state.region
        shown = as_you_type(self._raw, region)
        if self.field.text() != shown:
            self.field.setText(shown)
        self.field.setCursorPosition(len(shown))
        self._hint.setText(dial_hint(self._raw, region))
        self._back.setVisible(bool(self._raw))
        c = self.ctx.contacts.lookup(dialing.prepare_dial(self._raw, region).number) \
            if len(re.sub(r"\D", "", dialing.clean(self._raw))) >= 6 else None
        if c:
            self._match_avatar.set(c.effective_name, people.photo_for(c), c.phone_uid or c.effective_name)
            self._match_name.setText(c.effective_name)
        self._match_avatar.setVisible(bool(c))
        self._match_name.setVisible(bool(c))
        self._on_state("connection")

    def _on_state(self, name: str):
        if name in ("connection", "call"):
            ok = self.ctx.state.connected and not self.ctx.state.in_call
            self._call.setEnabled(ok and bool(self._raw))
            if not self.ctx.state.connected:
                self._status.setText("Connect your phone to place calls")
            elif self.ctx.state.in_call:
                self._status.setText("A call is in progress")
            else:
                self._status.setText("")
        if name == "region":
            self._refresh()

    def call(self):
        if self._raw and self.ctx.state.connected and not self.ctx.state.in_call:
            number = self._raw
            self.ctx.dial(number)
            self._raw = ""
            self._refresh()

    def focus_field(self):
        self.field.setFocus()

    def keyPressEvent(self, e):
        t = e.text()
        if t and (t in "0123456789*#+" or (t.isascii() and t.isalpha())) \
                and not self.field.hasFocus():
            self._append(t)
            self.keypad.flash(t)
            return
        super().keyPressEvent(e)
