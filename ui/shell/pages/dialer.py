"""Dialer: number entry, keypad, call button, audio, and contact suggestions.

Wide windows show suggestions beside the keypad; narrow ones show them under
the number entry. All pieces are shared with the compact window.
"""
from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from core.state import Connection

from ui.shell.components.controls import AudioSelector, CallButton, ContactSuggestions
from ui.shell.components.number_entry import (  # noqa: F401  (re-exported for callers/tests)
    NumberEntry, as_you_type, dial_hint, is_name_query, normalise_input,
)
from ui.shell.context import ShellContext
from ui.shell.keypad import Keypad
from ui.shell.widgets import LabeledSwitch, PageHeader, label, page_layout

WIDE = 720           # page width at which suggestions move beside the keypad
COLUMN_W = 360


class DialController:
    """Behaviour shared by the Dialer page and the compact window: entry ↔
    suggestions ↔ keypad ↔ call button. No call state of its own."""

    def __init__(self, ctx: ShellContext, entry: NumberEntry, keypad: Keypad,
                 call_btn: CallButton, suggestions: ContactSuggestions, status=None):
        self.ctx, self.entry, self.keypad = ctx, entry, keypad
        self.call_btn, self.sugg, self.status = call_btn, suggestions, status
        entry.changed.connect(self._on_changed)
        entry.submitted.connect(self.submit)
        entry.navigate.connect(suggestions.move)
        keypad.digit.connect(self._key)
        call_btn.clicked.connect(self.call)
        suggestions.picked.connect(self.pick)
        suggestions.call.connect(self.call_suggestion)
        ctx.state.changed.connect(lambda n: n in ("connection", "call", "region") and self.refresh())
        ctx.state.contacts_changed.connect(lambda: self._on_changed(entry.raw()))
        self._on_changed(entry.raw())

    def _key(self, d: str):
        self.entry.append(d)
        self.entry.focus()

    def _on_changed(self, raw: str):
        self.sugg.update_for(raw)
        self.refresh()

    def refresh(self):
        e = self.entry
        blocker = self.ctx.state.dial_blocker()
        if e.is_name_query():
            top = self.sugg.current()
            ok = False
            reason = f"Press Enter to choose {top.name}" if top else "No contact matches that name"
            if not self.sugg.items:
                e.preview.setText("No contact matches. Type a number to dial it.")
            else:
                e.preview.setText(f"Press Enter to choose {top.name}" if top else "")
        else:
            ok = e.is_dialable() and not blocker
            reason = blocker if (blocker and e.raw()) else ("" if ok else "Enter a number to call")
        voice = e.source == "voice"
        self.call_btn.set_label("Confirm call" if voice else "Call")
        target = e.plan().display if ok else ""
        self.call_btn.set_state(ok, blocker or reason, target)
        if voice and ok:
            e.preview.setText(f"Heard: {target}. Press Confirm call to dial.")
        if self.status is not None:
            self.status.setText(blocker)
            self.status.setVisible(bool(blocker))

    def submit(self):
        """Enter: call a manually entered number; pick the top match for a name."""
        e = self.entry
        if e.is_name_query():
            top = self.sugg.current()
            if top:
                self.pick(top)
            return
        if e.source == "voice":
            return                       # voice results need the explicit button
        self.call()

    def pick(self, s):
        self.entry.set_number(s.number, source="suggestion")
        self.entry.focus()

    def call(self):
        if not self.call_btn.isEnabled():
            return
        number = self.entry.raw()
        self.ctx.dial(number)
        self.entry.set_number("")

    def call_suggestion(self, s):
        if self.ctx.state.dial_blocker():
            self.pick(s)
            return
        self.ctx.dial(s.number)
        self.entry.set_number("")


class DialerPage(QWidget):
    REFRESH_SCREEN = True

    def _go_compact(self, on: bool):
        if on:
            self.compact_switch.set_checked_quietly(False)   # off again for next time
            self.ctx.command("compact")


    def __init__(self, ctx: ShellContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        v = page_layout(self)
        head = PageHeader("Dialer")
        # Far right: switch to the small dialer window (and back, from there).
        self.compact_switch = LabeledSwitch("Compact", False, "Switch to the compact dialer (Ctrl+Shift+M)")
        self.compact_switch.toggled.connect(self._go_compact)
        head.row.addWidget(self.compact_switch)
        v.addWidget(head)

        self.body = QHBoxLayout()
        self.body.setSpacing(28)
        v.addLayout(self.body, 1)

        # Dial column
        self.column = QWidget()
        self.column.setMaximumWidth(COLUMN_W + 40)
        col = QVBoxLayout(self.column)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(14)
        col.addStretch(1)
        self.entry = NumberEntry(ctx)
        col.addWidget(self.entry)
        self.narrow_slot = QVBoxLayout()
        col.addLayout(self.narrow_slot)
        self.keypad = Keypad(64)
        col.addWidget(self.keypad, 0, Qt.AlignmentFlag.AlignHCenter)
        col.addSpacing(4)
        self.call_btn = CallButton()
        col.addWidget(self.call_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        self.status = label("", "caption")
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        col.addWidget(self.status)
        # Voicemail: call the mailbox over Bluetooth, or see the phone's list
        self.vm_row = QWidget()
        vr = QHBoxLayout(self.vm_row)
        vr.setContentsMargins(0, 0, 0, 0)
        vr.setSpacing(8)
        vr.addStretch(1)
        self.vm_call = QPushButton("Call voicemail")
        self.vm_call.setProperty("kind", "chip")
        self.vm_call.setToolTip("Calls your voicemail (the number in Settings › Calling)")
        self.vm_call.clicked.connect(self.call_voicemail)
        self.vm_open = QPushButton("Voicemail on phone")
        self.vm_open.setProperty("kind", "chip")
        self.vm_open.setToolTip("Opens your phone's Phone app in Phone screen: tap Voicemail "
                                "to see the list and transcripts")
        self.vm_open.clicked.connect(self.open_voicemail)
        for b in (self.vm_call, self.vm_open):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            vr.addWidget(b)
        vr.addStretch(1)
        col.addWidget(self.vm_row)
        ctx.state.changed.connect(lambda name: name == "connection" and self.update_voicemail())
        self._screen_hooked = False
        self.audio = AudioSelector(ctx)
        col.addWidget(self.audio)
        col.addStretch(2)

        # Suggestions
        self.suggestions = ContactSuggestions(ctx)
        self.suggestions.setMinimumWidth(260)
        self.body.addWidget(self.column, 1)
        self._wide = None
        self.controller = DialController(ctx, self.entry, self.keypad, self.call_btn,
                                         self.suggestions, self.status)
        self.entry.changed.connect(lambda _: self._apply_layout())
        self._apply_layout()
        self.update_voicemail()

    # Compatibility for callers (window shortcuts, recents "edit before call")
    @property
    def field(self):
        return self.entry.field

    def set_number(self, number: str):
        self.entry.set_number(number)

    def focus_field(self):
        self.entry.focus()

    def call(self):
        self.controller.call()

    # Voicemail
    def _screen(self):
        """The Phone screen service (it lives on the Phone screen page)."""
        win = self.window()
        page = getattr(win, "pages", {}).get("phone_screen") if win is not self else None
        screen = getattr(page, "screen", None)
        if screen is not None and not self._screen_hooked:
            screen.changed.connect(self.update_voicemail)
            self._screen_hooked = True
        return screen

    def update_voicemail(self):
        """Each button only while its way to the phone is there."""
        self.vm_call.setVisible(self.ctx.state.connection == Connection.CONNECTED)
        screen = self._screen()
        self.vm_open.setVisible(bool(screen is not None and screen.reachable))
        self.vm_row.setVisible(not self.vm_call.isHidden() or not self.vm_open.isHidden())

    def call_voicemail(self):
        from core.services import voicemail
        n = voicemail.number()
        if not n:
            from ui.shell.components.toast import show_toast
            show_toast(self, "Set your voicemail number first, in Settings › Calling.\n"
                             + voicemail.HINT + ".")
            win = self.window()
            if hasattr(win, "navigate"):
                win.navigate("settings")
            return
        self.ctx.dial(n)

    def open_voicemail(self):
        screen = self._screen()
        if screen is None or not screen.show_phone_app():
            from ui.shell.components.toast import show_toast
            show_toast(self, "Phone screen can't reach the phone. Open Phone screen to set it up.")

    # Layout
    def _apply_layout(self):
        wide = self.width() >= WIDE
        if wide != self._wide:
            self._wide = wide
            self.suggestions.setParent(None)
            if wide:
                self.body.addWidget(self.suggestions, 1)
                self.suggestions.setMaximumHeight(16777215)
                self.suggestions.title.show()
                self.body.setAlignment(self.column, Qt.AlignmentFlag.AlignTop)
            else:
                self.narrow_slot.addWidget(self.suggestions)
                self.suggestions.title.hide()
            self.suggestions.show()
        if not wide:
            has = bool(self.entry.raw()) and bool(self.suggestions.items)
            self.suggestions.setVisible(has)
            self.suggestions.setFixedHeight(self.suggestions.preferred_height(2))
        self.keypad.set_key_size(self._fit_key_size())

    def _fit_key_size(self) -> int:
        """Largest key (40–64 px) that fits the height left over, so nothing overlaps."""
        used = 70 + self.entry.sizeHint().height() + self.call_btn.sizeHint().height() \
            + self.audio.sizeHint().height() + 14 * 5 + 24
        if self.suggestions.isVisibleTo(self) and not self._wide:
            used += self.suggestions.height() + 14
        avail = self.height() - used
        for k in (64, 60, 56, 52, 48, 44, 40):
            if 4 * k + 3 * max(10, k // 4) <= avail:
                return k
        return 40

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply_layout()

    def showEvent(self, e):
        screen = self._screen()
        if screen is not None and self.REFRESH_SCREEN:
            screen.refresh()                 # in the background: is the phone reachable by adb?
        self.update_voicemail()
        super().showEvent(e)
        self._apply_layout()
        QTimer.singleShot(0, self.entry.focus)

    def keyPressEvent(self, e):
        t = e.text()
        if t and (t in "0123456789*#+" or (t.isascii() and t.isalpha())) \
                and not self.entry.field.hasFocus():
            self.entry.append(t)
            self.keypad.flash(t)
            self.entry.focus()
            return
        super().keyPressEvent(e)
