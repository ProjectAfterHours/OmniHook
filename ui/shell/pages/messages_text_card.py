"""Settings › Messages text: the font and size of Google Messages' text.

Changes apply to the Messages page straight away (through
AppState.messages_text) and are saved in prefs.json. A sample conversation
row and two bubbles show the choice here too. Google Sans is Google's own
font, downloaded by their page and not installed on the computer, so for it
the sample uses a similar font and says so.
"""
from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QFontDatabase
from PyQt6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget

from core.config import save_pref
from ui.shell.pages import messages as m
from ui.shell.widgets import Card, form_row, hline, label, palette

# Fonts Google's page has itself, offered first.
PAGE_FONTS = (("Google Sans", "Google Sans (matches names)"), ("Roboto", "Roboto (Google's original)"))
_SKIP = ("emoji", "symbol", "mono", "math", "dingbat", "braille", "icons")


def installed_fonts() -> list[str]:
    """Installed fonts that can show ordinary text, one per family."""
    out = []
    for fam in QFontDatabase.families():
        low = fam.lower()
        if fam.startswith(".") or any(w in low for w in _SKIP):
            continue
        if QFontDatabase.WritingSystem.Latin not in QFontDatabase.writingSystems(fam):
            continue
        # Noto has a family per script (Noto Sans Arabic, …): keep the main ones.
        if low.startswith(("noto sans ", "noto serif ")):
            continue
        if fam not in (f for f, _ in PAGE_FONTS) and fam not in out:
            out.append(fam)
    return sorted(out, key=str.lower)


class MessagesTextCard(Card):
    def __init__(self, ctx, parent=None):
        # Settings › Messages: Text here, then Dictation (dictation_card) below.
        super().__init__("Messages", "", parent)
        self.body.addWidget(label("Text", "section"))
        self.body.addWidget(label("The font and size of your conversations and the list beside "
                                  "them. Changes show in Messages straight away.", "muted", wrap=True))
        self.ctx = ctx
        font, size = m.text_prefs()

        self.font_box = QComboBox()
        self.font_box.setAccessibleName("Font")
        self.font_box.setMinimumWidth(240)
        for fam, text in PAGE_FONTS:
            self.font_box.addItem(text, fam)
        self.font_box.insertSeparator(self.font_box.count())
        for fam in installed_fonts():
            self.font_box.addItem(fam, fam)
        i = self.font_box.findData(font)
        if i < 0:                                   # a font that has since been removed
            self.font_box.addItem(font, font)
            i = self.font_box.count() - 1
        self.font_box.setCurrentIndex(i)
        self.font_box.currentIndexChanged.connect(self._changed)
        self.body.addWidget(form_row("Font", self.font_box, "Google Sans is the font Google uses "
                                     "for names"))
        self.body.addWidget(hline())

        sz = QWidget()
        sh = QHBoxLayout(sz)
        sh.setContentsMargins(0, 0, 0, 0)
        sh.setSpacing(10)
        self.size_slider = QSlider(Qt.Orientation.Horizontal)
        self.size_slider.setAccessibleName("Text size")
        self.size_slider.setRange(*m.SIZES)
        self.size_slider.setValue(size)
        self.size_slider.setFixedWidth(180)
        self.size_slider.valueChanged.connect(self._changed)
        self.size_lbl = label("", "caption")
        self.size_lbl.setMinimumWidth(40)
        sh.addWidget(self.size_slider)
        sh.addWidget(self.size_lbl)
        self.body.addWidget(form_row("Size", sz, "Messages and names; the previews in the list "
                                     "are one size smaller"))
        self.body.addWidget(hline())

        # Sample: one row of the conversation list and two bubbles.
        self.sample = QFrame()
        sv = QVBoxLayout(self.sample)
        sv.setContentsMargins(16, 12, 16, 14)
        sv.setSpacing(8)
        self.s_name = QLabel("Alex Rivera")
        self.s_snip = QLabel("Sounds good, see you at 6")
        sv.addWidget(self.s_name)
        sv.addWidget(self.s_snip)
        sv.addSpacing(6)
        self.s_in = QLabel("Are we still on for dinner tonight?")
        self.s_out = QLabel("Yes! I'll grab a table for four.")
        for b, align in ((self.s_in, Qt.AlignmentFlag.AlignLeft), (self.s_out, Qt.AlignmentFlag.AlignRight)):
            sv.addWidget(b, 0, align)
        self.body.addWidget(self.sample)
        self.note = label("", "caption", wrap=True)
        self.body.addWidget(self.note)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        self.reset_btn = QPushButton("Reset")
        self.reset_btn.setToolTip(f"Back to {m.DEFAULT_FONT} at {m.DEFAULT_SIZE} px")
        self.reset_btn.clicked.connect(self.reset)
        bottom.addWidget(self.reset_btn)
        self.body.addLayout(bottom)

        self._save = QTimer(self, singleShot=True, interval=400)
        self._save.timeout.connect(self._store)
        self._show()

    # ── state ─────────────────────────────────────────────────────────────────
    def choice(self) -> tuple[str, int]:
        return str(self.font_box.currentData()), self.size_slider.value()

    def reset(self):
        self.font_box.setCurrentIndex(self.font_box.findData(m.DEFAULT_FONT))
        self.size_slider.setValue(m.DEFAULT_SIZE)

    def _changed(self, *_):
        self._show()
        self.ctx.state.set("messages_text", self.choice())
        self._save.start()

    def _store(self):
        font, size = self.choice()
        save_pref("messages_font", font)
        save_pref("messages_font_size", size)

    # ── sample ────────────────────────────────────────────────────────────────
    def _show(self):
        font, size = self.choice()
        self.size_lbl.setText(f"{size} px")
        self.reset_btn.setEnabled((font, size) != (m.DEFAULT_FONT, m.DEFAULT_SIZE))
        installed = font in QFontDatabase.families()
        self.note.setText("" if installed else
                          f"{font} comes with Google's page, so this sample uses a similar font. "
                          "Messages shows the real one.")
        self.note.setVisible(not installed)
        self.retheme(palette())

    def retheme(self, p):
        # Fonts go in the style sheet too: the app's theme sets label sizes,
        # which would win over setFont().
        font, size = self.choice()
        fam = font.replace('"', "")

        def look(px: int, weight: int = 400) -> str:
            return f'font-family: "{fam}"; font-size: {px}px; font-weight: {weight};'
        pad = "padding: 9px 14px; border-radius: 18px;"
        self.sample.setStyleSheet(f"QFrame {{ background: {p.window}; border-radius: 12px; }}")
        self.s_name.setStyleSheet(f"color: {p.text}; background: transparent; {look(size, 500)}")
        self.s_snip.setStyleSheet(f"color: {p.text_muted}; background: transparent; {look(size - 1)}")
        self.s_in.setStyleSheet(f"color: {p.text}; background: {p.surface_alt}; {pad} {look(size)}")
        self.s_out.setStyleSheet(f"color: {p.on_accent}; background: {p.accent}; {pad} {look(size)}")
