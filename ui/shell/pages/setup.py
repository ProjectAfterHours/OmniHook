"""Set up: what OmniHook needs on this computer to take calls, with fixes.

Shows AppState.setup (core/services/setup_check.py). Opens by itself at
start-up when something needs fixing; also reachable from Diagnostics and
the phone card in the sidebar.
"""
from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QPushButton, QScrollArea, QVBoxLayout, QWidget

from core.services.setup_check import OK, PROBLEM, SUGGEST
from ui.shell.context import ShellContext
from ui.shell.widgets import Card, PageHeader, StatusDot, clear_layout, label, page_layout

ROLE = {OK: "success", PROBLEM: "danger", SUGGEST: "warning"}


class SetupPage(QWidget):
    def __init__(self, ctx: ShellContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        v = page_layout(self)
        v.addWidget(PageHeader("Set up"))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        body.setObjectName("Page")
        col = QVBoxLayout(body)
        col.setContentsMargins(0, 0, 8, 0)
        col.setSpacing(16)
        scroll.setWidget(body)
        v.addWidget(scroll, 1)

        self.summary = Card()
        self.headline = label("", "title")
        self.subline = label("", "muted", wrap=True)
        self.summary.body.addWidget(self.headline)
        self.summary.body.addWidget(self.subline)
        col.addWidget(self.summary)

        self.list = Card("What OmniHook needs")
        self._rows = QVBoxLayout()
        self._rows.setSpacing(14)
        self.list.body.addLayout(self._rows)
        self.again = QPushButton("Check again")
        self.again.clicked.connect(lambda: ctx.command("setup_action", "recheck"))
        self.list.body.addWidget(self.again, 0, Qt.AlignmentFlag.AlignLeft)
        col.addWidget(self.list)
        from ui.shell.pages.getting_started import GettingStarted
        self.getting_started = GettingStarted(ctx)
        col.addWidget(self.getting_started)
        col.addStretch(1)

        self.buttons: dict[str, QPushButton] = {}
        ctx.state.changed.connect(lambda n: n == "setup" and self.refresh())
        self.refresh()

    def refresh(self):
        rep = self.ctx.state.setup
        if not rep.checked:
            self.headline.setText("Checking this computer…")
            self.subline.setText("")
        elif rep.busy:
            self.headline.setText(rep.busy)
            self.subline.setText("")
        elif rep.problems:
            n = len(rep.problems)
            self.headline.setText("OmniHook needs one thing before it can take calls" if n == 1
                                  else f"OmniHook needs {n} things before it can take calls")
            self.subline.setText(rep.message or "Fix them in order, top to bottom.")
        else:
            self.headline.setText("Everything's ready")
            tip = (" One recommendation below." if any(c.status == SUGGEST for c in rep.checks)
                   else "")
            self.subline.setText(rep.message or "Calls from your phone will ring here." + tip)

        clear_layout(self._rows)
        self.buttons = {}
        for c in rep.checks:
            row = QHBoxLayout()
            row.setSpacing(12)
            dot = StatusDot()
            dot.set_role(ROLE.get(c.status, "text_muted"))
            row.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)
            text = QVBoxLayout()
            text.setSpacing(2)
            text.addWidget(label(c.title))
            if c.detail and c.status != OK:
                text.addWidget(label(c.detail, "caption", wrap=True))
            row.addLayout(text, 1)
            if c.action and (c.status in (PROBLEM, SUGGEST) or c.action == "cancel_voice"):
                b = QPushButton(c.action_label)
                if c.action == "fix_calls":
                    b.setProperty("kind", "primary")
                b.setEnabled(not rep.busy or c.action == "cancel_voice")
                b.clicked.connect(lambda _=False, a=c.action: self.ctx.command("setup_action", a))
                row.addWidget(b, 0, Qt.AlignmentFlag.AlignTop)
                self.buttons[c.action] = b
            holder = QWidget()
            holder.setLayout(row)
            self._rows.addWidget(holder)
        self.again.setEnabled(not rep.busy)
