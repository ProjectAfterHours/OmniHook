"""Settings › Messages › Dictation: set up Speech Note for the Messages "Dictate message" button.

A section inside the Messages card, under Text, so it's clearly about
texting (not voice dialing).

Like the click-to-dial extension it's optional and installed on request,
here or from the first click on Dictate message (same set-up, shared).
"""
from __future__ import annotations

from PyQt6.QtCore import QProcess, Qt
from PyQt6.QtWidgets import QHBoxLayout, QMessageBox, QProgressBar, QPushButton, QVBoxLayout, QWidget

from core.services import speech_note_setup as sn
from ui.shell.widgets import form_row, hline, label, palette

MODEL_SIZE = "about 260 MB"


def question(st: str) -> str:
    """What set-up will do, for the confirmation."""
    if st == sn.NOT_INSTALLED:
        size = sn.download_size()
        size = f"about {size}" if size else "a large download"
        return ("Dictation uses Speech Note, a free app that turns your speech into text on this "
                "computer: nothing you say is sent online.\n\n"
                f"Download Speech Note from Flathub ({size}, more once installed, plus its "
                f"speech model, {MODEL_SIZE}) and set it up now? It runs in the background; "
                "you can keep using OmniHook.")
    if st == sn.NO_MODEL:
        return (f"Speech Note needs its speech model ({MODEL_SIZE}) for dictation. "
                "Download it and set Speech Note up for OmniHook now?")
    return ("Set Speech Note up for OmniHook now? It lets OmniHook start dictation, turns off "
            "Speech Note's own banners (OmniHook shows its own status) and keeps dictated text "
            "out of notifications. Speech Note closes for a moment.")


def offer_setup(parent, st: str = "") -> bool:
    """Ask, then start the set-up. True if it started (or was running)."""
    ctl = sn.controller()
    if ctl.busy:
        return True
    st = st or sn.status()
    if st in (sn.READY, sn.UNAVAILABLE):
        return False
    r = QMessageBox.question(parent, "Set up dictation", question(st))
    if r != QMessageBox.StandardButton.Yes:
        return False
    ctl.start()
    return True


class DictationCard(QWidget):
    """The Dictation section (a divider, heading and rows) for the Messages card."""

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(12)
        self.body.addWidget(hline())
        self.body.addWidget(label("Dictation", "section"))
        self.body.addWidget(label("Talk instead of typing: click Dictate message under a "
                                  "conversation. Speech Note turns your speech into text, offline.",
                                  "muted", wrap=True))
        self.ctx = ctx
        self.ctl = sn.controller()
        btns = QWidget()
        bh = QHBoxLayout(btns)
        bh.setContentsMargins(0, 0, 0, 0)
        bh.setSpacing(8)
        self.setup_btn = QPushButton()
        self.setup_btn.setProperty("kind", "primary")
        self.setup_btn.clicked.connect(lambda: offer_setup(self))
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.ctl.cancel)
        self.open_btn = QPushButton("Open Speech Note")
        self.open_btn.clicked.connect(self._open)
        self.remove_btn = QPushButton("Remove")
        self.remove_btn.clicked.connect(self._remove)
        for b in (self.setup_btn, self.stop_btn, self.open_btn, self.remove_btn):
            bh.addWidget(b)
        self.row = form_row("Speech Note", btns, "A free app from Flathub that does the listening")
        self.body.addWidget(self.row)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        self.body.addWidget(self.bar)
        self.note = label("", "caption", wrap=True)
        self.note.setTextFormat(Qt.TextFormat.RichText)
        self.body.addWidget(self.note)
        self._msg = ""
        self.ctl.progress.connect(self._on_progress)
        self.ctl.finished.connect(self._on_finished)
        self.ctl.changed.connect(self.refresh)
        self.refresh()

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh()

    def refresh(self):
        busy = self.ctl.busy
        st = sn.status() if not busy else ""
        self.setVisible(st != sn.UNAVAILABLE)
        installed = st in (sn.NO_MODEL, sn.NEEDS_SETUP, sn.READY)
        self.setup_btn.setVisible(not busy and st in (sn.NOT_INSTALLED, sn.NO_MODEL, sn.NEEDS_SETUP))
        self.setup_btn.setText({sn.NOT_INSTALLED: "Download and set up",
                                sn.NO_MODEL: "Download speech model"}.get(st, "Set up"))
        self.stop_btn.setVisible(busy)
        self.open_btn.setVisible(not busy and installed)
        self.remove_btn.setVisible(not busy and installed and sn.flatpak_installed())
        self.bar.setVisible(busy)
        if busy:
            self._on_progress(*self.ctl.last)
            return
        p = palette()
        word, color, rest = {
            sn.READY: ("Ready", p.success, "Speech Note is set up for dictation. It works offline: "
                       "nothing you say leaves this computer."),
            sn.NEEDS_SETUP: ("Needs set-up", p.danger, "Speech Note is installed but isn't set up "
                             "for OmniHook yet."),
            sn.NO_MODEL: ("No speech model", p.danger, "Speech Note needs a speech model "
                          f"({MODEL_SIZE})."),
            sn.NOT_INSTALLED: ("Not installed", p.text_muted, "Downloads Speech Note from Flathub "
                               "and its speech model, and sets them up. No password needed."),
        }.get(st, ("", p.text_muted, ""))
        extra = f" {self._msg}" if self._msg and st != sn.READY else ""
        self.note.setText(f'<span style="color:{color}; font-weight:600">{word}</span>'
                          + (f" · {rest}" if rest else "") + extra)

    def _on_progress(self, text: str, pct: int):
        if pct < 0:
            self.bar.setRange(0, 0)
        else:
            self.bar.setRange(0, 100)
            self.bar.setValue(pct)
        self.note.setText((text or "Setting up…") + (f" {pct}%" if 0 <= pct < 100 else ""))

    def _on_finished(self, ok: bool, msg: str):
        self._msg = "" if ok else msg
        self.refresh()

    def _open(self):
        if sn.flatpak_installed():
            QProcess.startDetached("flatpak", ["run", sn.APP_ID])
        else:
            QProcess.startDetached("dsnote", [])

    def _remove(self):
        r = QMessageBox.question(
            self, "Remove Speech Note",
            "Uninstall Speech Note? Dictation stops working until it's set up again. "
            "Its speech model and settings stay on this computer, so setting it up again "
            "is quicker.")
        if r == QMessageBox.StandardButton.Yes:
            sn.remove()
            self.refresh()
