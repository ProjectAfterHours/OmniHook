"""Getting started: the steps after the set-up checks, from a paired phone to
a first call, with the optional extras. Read-only: built from what OmniHook
already knows (connection, contacts, call history, Messages, dictation);
each step's button goes where it's done."""
from __future__ import annotations

from dataclasses import dataclass

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from ui.shell.context import ShellContext
from ui.shell.widgets import Card, StatusDot, clear_layout, label


@dataclass(frozen=True)
class Step:
    key: str
    title: str
    detail: str
    done: bool
    action: str = ""          # button text; "" = none
    optional: bool = False


def steps(connected: bool, contacts: int, calls: int, messages_on: bool,
          dictation_ready: bool, dictation_possible: bool) -> list[Step]:
    out = [
        Step("connect", "Connect your phone",
             "Your paired phone connects by itself when Bluetooth is on and it's nearby. "
             "If it doesn't, connect it here.",
             connected, "" if connected else "Connect"),
        Step("contacts", f"Contacts: {contacts} from your phone" if contacts else "Get your contacts",
             "OmniHook copies your phone's contacts over Bluetooth. If none arrive, allow "
             "contact sharing on the phone (Settings › Connected devices › your computer › "
             "Contacts), then sync.",
             contacts > 0, "" if contacts or not connected else "Sync now"),
        Step("call", "Make your first call",
             "Open the Dialer and call someone, or a number you know answers, such as your "
             "voicemail. The call uses this computer's speaker and microphone.",
             calls > 0, "" if calls else "Open Dialer"),
        Step("messages", "Text from this computer",
             "Google Messages, paired with your phone by a QR code, in OmniHook.",
             messages_on, "" if messages_on else "Set up Messages", optional=True),
    ]
    if dictation_possible:
        out.append(Step("dictation", "Dictate messages",
                        "Speech Note turns what you say into a message. It runs offline.",
                        dictation_ready, "" if dictation_ready else "Set up", optional=True))
    return out


class GettingStarted(Card):
    def __init__(self, ctx: ShellContext, parent=None):
        super().__init__("Getting started", parent=parent)
        self.ctx = ctx
        self._rows = QVBoxLayout()
        self._rows.setSpacing(14)
        self.body.addLayout(self._rows)
        self.buttons: dict[str, QPushButton] = {}
        st = ctx.state
        st.changed.connect(lambda n: n in ("connection", "sync", "messages_on") and self.refresh())
        st.contacts_changed.connect(self.refresh)
        st.calls_changed.connect(self.refresh)
        self.refresh()

    def _facts(self) -> dict:
        st, cs = self.ctx.state, self.ctx.contacts
        try:
            contacts = len(cs.all())
            calls = len(cs.recent_calls(1))
        except Exception:
            contacts = calls = 0
        from core.services import speech_note_setup as sn
        status = sn.status()
        return dict(connected=st.connected, contacts=contacts, calls=calls,
                    messages_on=bool(getattr(st, "messages_on", False)),
                    dictation_ready=status == sn.READY,
                    dictation_possible=status != sn.UNAVAILABLE)

    def refresh(self):
        clear_layout(self._rows)
        self.buttons = {}
        for s in steps(**self._facts()):
            row = QHBoxLayout()
            row.setSpacing(12)
            dot = StatusDot()
            dot.set_role("success" if s.done else ("text_muted" if s.optional else "accent"))
            row.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)
            text = QVBoxLayout()
            text.setSpacing(2)
            text.addWidget(label(s.title + ("  (optional)" if s.optional and not s.done else "")))
            if not s.done:
                text.addWidget(label(s.detail, "caption", wrap=True))
            row.addLayout(text, 1)
            if s.action:
                b = QPushButton(s.action)
                b.clicked.connect(lambda _=False, k=s.key: self._go(k))
                row.addWidget(b, 0, Qt.AlignmentFlag.AlignTop)
                self.buttons[s.key] = b
            holder = QWidget()
            holder.setLayout(row)
            self._rows.addWidget(holder)

    def _go(self, key: str):
        c = self.ctx.command
        {"connect": lambda: c("reconnect"),
         "contacts": lambda: c("sync"),
         "call": lambda: c("navigate", "dialer"),
         "messages": lambda: c("navigate", "messages"),
         "dictation": lambda: c("navigate", "settings")}[key]()
