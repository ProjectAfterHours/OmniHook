"""Multi-call UI: waiting-call banner, the list of calls, and call operations.

Everything shown comes from AppState (calls, call_ops, pending_op,
call_error), which only telephony.manager.CallManager writes. Buttons send
ctx.command("call_op", key) / ("add_call", number); nothing here changes
state, so the screen always shows what the phone reported.
"""
from __future__ import annotations

import time

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (QDialog, QFrame, QGridLayout, QHBoxLayout, QMenu, QMessageBox, QPushButton,
                             QVBoxLayout, QWidget)

from telephony.model import CallStatus
from ui.design import icons
from ui.shell.widgets import Avatar, label, palette, polish

ORDER = ("hold_answer", "end_answer", "decline_waiting",
         "swap", "merge", "end_active", "end_held", "transfer")
WAITING_OPS = ("hold_answer", "end_answer", "decline_waiting")


def who(c, ctx=None) -> str:
    if c.name:
        return c.name
    if c.number:
        return ctx.fmt(c.number) if ctx is not None else c.number
    return "Unknown caller"


def set_avatar(avatar, ctx, c):
    """Same photo and colour as the main call screen for this caller."""
    from core.services import people
    contact = ctx.contacts.get(c.contact_id) if c.contact_id else None
    shown = who(c, ctx)
    avatar.set(c.name, people.photo_for(contact), (contact.phone_uid if contact else "") or shown)


def fmt_duration(secs) -> str:
    if secs is None:
        return ""
    h, rem = divmod(int(secs), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def call_status_text(c, now: float) -> str:
    parts = [c.status.label]
    if c.multiparty:
        parts[0] = "In conference" if c.status == CallStatus.ACTIVE else "Conference on hold"
    d = c.duration(now)
    if d is not None and c.status.connected:
        parts.append(fmt_duration(d) if c.started_known else f"{fmt_duration(d)}+")
    return " · ".join(parts)


def clear_layout(layout):
    """Remove and detach widgets now (deleteLater alone leaves them painted until
    the event loop gets to it)."""
    while layout.count():
        w = layout.takeAt(0).widget()
        if w is not None:
            w.hide()
            w.setParent(None)
            w.deleteLater()


def op_button(op, compact: bool = False) -> QPushButton:
    b = QPushButton(op.label)
    b.setProperty("kind", "op")
    if op.key == "hold_answer":
        b.setProperty("tone", "primary")
    elif op.destructive or op.key == "decline_waiting":
        b.setProperty("tone", "danger")
    b.setEnabled(op.enabled)
    b.setToolTip(op.reason)
    b.setAccessibleName(op.label)
    b.setAccessibleDescription(op.reason)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


def run_op(ctx, op, parent=None) -> bool:
    """Confirm if the operation asks for it, then send it."""
    if op.confirm:
        r = QMessageBox.question(parent, op.label, op.confirm,
                                 QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                 QMessageBox.StandardButton.Cancel)
        if r != QMessageBox.StandardButton.Yes:
            return False
    ctx.command("call_op", op.key)
    return True


class CallRow(QFrame):
    def __init__(self, ctx, compact: bool, parent=None):
        super().__init__(parent)
        self.setObjectName("CallRow")
        self.ctx = ctx
        self.session_id = ""
        h = QHBoxLayout(self)
        h.setContentsMargins(8, 6, 6, 6)
        h.setSpacing(10)
        self.avatar = Avatar(28 if compact else 34)
        h.addWidget(self.avatar)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.name = label("", "")
        self.name.setStyleSheet("font-weight: 600;")
        self.status = label("", "caption")
        col.addWidget(self.name)
        col.addWidget(self.status)
        h.addLayout(col, 1)
        self.more = QPushButton()
        self.more.setProperty("kind", "icon")
        self.more.setFixedSize(32, 32)
        self.more.setToolTip("More for this caller")
        self.more.clicked.connect(self._menu)
        h.addWidget(self.more)
        self._ops = []

    def set_call(self, c, ops, now):
        self.session_id = c.session_id
        set_avatar(self.avatar, self.ctx, c)
        self.name.setText(who(c, self.ctx))
        self.name.setToolTip(self.ctx.fmt(c.number) if c.name else "")
        self.status.setText(call_status_text(c, now))
        role = {CallStatus.ACTIVE: "status-active", CallStatus.HELD: "status-held"}.get(c.status, "caption")
        if self.status.property("role") != role:
            self.status.setProperty("role", role)
            polish(self.status)
        self.setProperty("current", c.status == CallStatus.ACTIVE)
        polish(self)
        self._ops = [o for o in ops if o.target == c.session_id]
        self.more.setVisible(bool(self._ops))
        self.more.setIcon(icons.icon("more", palette().text, 18))
        self.setAccessibleName(f"{who(c, self.ctx)}, {self.status.text()}")

    def update_time(self, c, now):
        self.status.setText(call_status_text(c, now))

    def _menu(self):
        m = QMenu(self)
        for op in self._ops:
            a = m.addAction(op.label)
            a.setEnabled(op.enabled and not self.ctx.state.pending_op)
            a.triggered.connect(lambda _=False, o=op: run_op(self.ctx, o, self))
        m.exec(self.more.mapToGlobal(self.more.rect().bottomLeft()))


class WaitingBanner(QFrame):
    def __init__(self, ctx, compact: bool, parent=None):
        super().__init__(parent)
        self.setObjectName("WaitingCall")
        self.ctx = ctx
        v = QVBoxLayout(self)
        v.setContentsMargins(12, 10, 12, 10)
        v.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(10)
        self.avatar = Avatar(30 if compact else 38)
        top.addWidget(self.avatar)
        col = QVBoxLayout()
        col.setSpacing(0)
        col.addWidget(label("Call waiting", "caption"))
        self.name = label("", "")
        self.name.setStyleSheet("font-weight: 600;")
        col.addWidget(self.name)
        self.number = label("", "caption")
        col.addWidget(self.number)
        top.addLayout(col, 1)
        v.addLayout(top)
        self.compact = compact
        # Compact: "Hold and answer" on its own row, the other two below.
        self.btns = QGridLayout() if compact else QHBoxLayout()
        self.btns.setSpacing(6 if compact else 8)
        v.addLayout(self.btns)
        self.note = label("", "caption", wrap=True)
        v.addWidget(self.note)
        self.setAccessibleName("Call waiting")

    def set_call(self, c, ops: dict, pending: str):
        set_avatar(self.avatar, self.ctx, c)
        self.name.setText(who(c, self.ctx))
        self.number.setText(self.ctx.fmt(c.number) if c.name and c.number else "")
        self.number.setVisible(bool(self.number.text()))
        clear_layout(self.btns)
        notes = []
        placed = 0
        for key in WAITING_OPS:
            op = ops.get(key)
            if op is None:
                continue
            b = op_button(op)
            b.setEnabled(op.enabled and not pending)
            b.clicked.connect(lambda _=False, o=op: run_op(self.ctx, o, self))
            if self.compact:
                if key == "hold_answer":
                    self.btns.addWidget(b, 0, 0, 1, 2)
                else:
                    self.btns.addWidget(b, 1, placed % 2)
                    placed += 1
            else:
                self.btns.addWidget(b)
            if not op.enabled:
                notes.append(op.reason)
        if not self.compact:
            self.btns.addStretch(1)
        self.note.setText(" ".join(notes))
        self.note.setVisible(bool(notes))


class MultiCallPanel(QFrame):
    """Shown whenever the phone reports more than one call."""

    def __init__(self, ctx, compact: bool = False, parent=None):
        super().__init__(parent)
        self.setObjectName("MultiCall")
        self.ctx = ctx
        self.compact = compact
        v = QVBoxLayout(self)
        v.setContentsMargins(10, 10, 10, 10)
        v.setSpacing(8)
        self.waiting = WaitingBanner(ctx, compact)
        v.addWidget(self.waiting)
        self.header = label("", "caption")
        v.addWidget(self.header)
        self.rows_box = QVBoxLayout()
        self.rows_box.setSpacing(2)
        v.addLayout(self.rows_box)
        self.rows: list[CallRow] = []
        self.ops_row = QGridLayout() if compact else QHBoxLayout()
        self.ops_row.setSpacing(6 if compact else 8)
        v.addLayout(self.ops_row)
        self.status = label("", "caption", wrap=True)
        v.addWidget(self.status)
        self.op_buttons: dict[str, QPushButton] = {}
        self._tick = QTimer(self, interval=1000)
        self._tick.timeout.connect(self._update_times)
        ctx.state.changed.connect(self._on_state)
        self.refresh()

    def _on_state(self, name):
        if name in ("calls", "call_ops", "pending_op", "call_error"):
            self.refresh()

    @property
    def relevant(self) -> bool:
        return len(self.ctx.state.calls) > 1

    def refresh(self):
        st = self.ctx.state
        calls = st.calls
        show = len(calls) > 1
        self.setVisible(show)
        if not show:
            self._tick.stop()
            return
        now = time.monotonic()
        ops = st.call_ops
        pending = st.pending_op
        waiting = [c for c in calls if c.status == CallStatus.WAITING]
        others = [c for c in calls if c.status != CallStatus.WAITING]
        self.waiting.setVisible(bool(waiting))
        if waiting:
            self.waiting.set_call(waiting[0], ops, pending)
        conf = [c for c in others if c.multiparty]
        self.header.setText(f"Conference · {len(conf)} people" if len(conf) > 1
                            else (f"{len(others)} calls" if len(others) > 1 else ""))
        self.header.setVisible(bool(self.header.text()) and not waiting)
        while len(self.rows) < len(others):
            r = CallRow(self.ctx, self.compact)
            self.rows.append(r)
            self.rows_box.addWidget(r)
        # Compact window: with a call waiting there's only room for the banner
        # (the window's header already shows the current call).
        shown = [] if (self.compact and waiting) else others
        for r, c in zip(self.rows, shown):
            r.set_call(c, list(ops.values()), now)
            r.show()
        for r in self.rows[len(shown):]:
            r.hide()
        # operation buttons (waiting-call ones live in the banner)
        clear_layout(self.ops_row)
        self.op_buttons = {}
        for key in ORDER:
            op = ops.get(key)
            if op is None or key in WAITING_OPS:
                continue
            b = op_button(op)
            b.setEnabled(op.enabled and not pending)
            b.clicked.connect(lambda _=False, o=op: run_op(self.ctx, o, self))
            if self.compact:
                n = len(self.op_buttons)
                self.ops_row.addWidget(b, n // 2, n % 2)
            else:
                self.ops_row.addWidget(b)
            self.op_buttons[key] = b
        if not self.compact:
            self.ops_row.addStretch(1)
        if pending:
            text, role = "Waiting for your phone…", "caption"
        elif st.call_error:
            text, role = st.call_error, "error"
        else:
            text, role = "", "caption"
        self.status.setText(text)
        self.status.setVisible(bool(text))
        if self.status.property("role") != role:
            self.status.setProperty("role", role)
            polish(self.status)
        if not self._tick.isActive():
            self._tick.start()

    def _update_times(self):
        now = time.monotonic()
        others = [c for c in self.ctx.state.calls if c.status != CallStatus.WAITING]
        for r, c in zip(self.rows, others):
            r.update_time(c, now)


class AddCallDialog(QDialog):
    """Pick or type a second number. The phone holds the current call itself."""

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        from ui.shell.components.controls import CallButton, ContactSuggestions
        from ui.shell.components.number_entry import NumberEntry
        self.ctx = ctx
        self.number = ""
        self.setWindowTitle("Add caller")
        self.setMinimumWidth(380)
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 16, 16, 16)
        v.setSpacing(10)
        hint = label("Your current call goes on hold while you call someone else. "
                     "You can then merge the calls or swap between them.", "caption", wrap=True)
        v.addWidget(hint)
        self.entry = NumberEntry(ctx, compact=True)
        v.addWidget(self.entry)
        self.suggestions = ContactSuggestions(ctx, title=False)
        v.addWidget(self.suggestions)
        self.call_btn = CallButton("Call")
        v.addWidget(self.call_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        self.entry.changed.connect(self._update)
        self.entry.submitted.connect(self._submit)
        self.entry.navigate.connect(self.suggestions.move)
        self.suggestions.picked.connect(lambda s: self._accept_number(s.number))
        self.suggestions.call.connect(lambda s: self._accept_number(s.number))
        self.call_btn.clicked.connect(self._submit)
        self._update("")
        QTimer.singleShot(0, self.entry.focus)

    def _update(self, _text):
        q = self.entry.raw()
        self.suggestions.update_for(q, limit=5)
        self.suggestions.setVisible(bool(self.suggestions.items))
        ok = self.entry.is_dialable()
        self.call_btn.set_state(ok, "" if ok else "Enter a number or pick a contact")

    def _submit(self, *_):
        if self.entry.is_name_query():
            s = self.suggestions.current()
            if s is not None:
                self._accept_number(s.number)
            return
        if self.entry.is_dialable():
            self._accept_number(self.entry.raw())

    def _accept_number(self, number: str):
        self.number = number
        self.accept()
