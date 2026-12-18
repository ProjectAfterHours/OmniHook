"""In-call "Phone menu" panel: menu options as buttons, input prompts, hold status.

Clicking an option sends that key through the normal keypad path. Nothing is
pressed automatically.
"""
from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from ui.shell.widgets import label, polish

KEY_NAMES = {"*": "star", "#": "pound"}


class ElidedLabel(QLabel):
    """One line; shortened with … to fit, full text in the tooltip."""

    def __init__(self, text: str):
        super().__init__()
        self._full = text
        self.setToolTip(text)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(40)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.setText(self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, self.width()))


class IvrPanel(QWidget):
    def __init__(self, ctx, engine, parent=None):
        super().__init__(parent)
        self.ctx, self.engine = ctx, engine
        self.setAccessibleName("Phone menu")
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 8, 0, 0)
        v.setSpacing(8)
        self.status = label("Listening for menu options…", "caption", wrap=True)
        v.addWidget(self.status)
        # What it's hearing right now: shows the assistant is working and, when
        # no options appear, why (e.g. a menu that wants you to say your choice).
        self.caption = label("", "caption", wrap=True)
        self.caption.setObjectName("IvrCaption")
        self.caption.setAccessibleName("What the phone menu is saying")
        self.caption.setMaximumHeight(self.caption.fontMetrics().lineSpacing() * 3 + 4)
        self.caption.hide()
        v.addWidget(self.caption)
        self.prompt = label("", "", wrap=True)
        self.prompt.setObjectName("IvrPrompt")
        v.addWidget(self.prompt)
        self.list = QVBoxLayout()
        self.list.setSpacing(6)
        v.addLayout(self.list)
        # Spoken choices: things to say aloud (we can't say them for you)
        self.say_title = label("You can say", "caption")
        self.say_title.setObjectName("IvrSayTitle")
        self.say = label("", "", wrap=True)
        self.say.setObjectName("IvrSay")
        self.say.setTextFormat(Qt.TextFormat.PlainText)
        self.say.setAccessibleName("Things you can say to this phone menu")
        for w in (self.say_title, self.say):
            w.hide()
            v.addWidget(w)
        v.addStretch(1)
        self.foot = label("Only the other side is listened to. Nothing is recorded.", "caption", wrap=True)
        v.addWidget(self.foot)
        self.buttons: dict[str, QPushButton] = {}
        self._session = None
        engine.session_changed.connect(self._bind)
        self._bind()

    def _bind(self):
        s = self.engine.ivr
        if s is self._session:
            return
        if self._session is not None:
            for sig, slot in ((self._session.changed, self.refresh),
                              (self._session.caption_changed, self._show_caption)):
                try:
                    sig.disconnect(slot)
                except (TypeError, RuntimeError):
                    pass
        self._session = s
        if s is not None:
            s.changed.connect(self.refresh)
            s.caption_changed.connect(self._show_caption)
        self.refresh()
        self._show_caption()

    def _show_caption(self):
        s = self._session
        text = getattr(s, "caption", "") if s is not None else ""
        if not text:
            self.caption.hide()
            return
        # keep the end of a long line: that's the part being said now
        words = text.split()
        if len(words) > 28:
            text = "… " + " ".join(words[-28:])
        self.caption.setText(f"\u201c{text}\u201d")
        self.caption.show()
        if s is not None and not s.options and not s.on_hold and s.utterances >= 2 \
                and not getattr(s, "say", None):
            self.status.setText("Hearing the menu, but no \u201cpress a number\u201d choices yet. "
                                "If it asks you to say what you need, just speak.")

    def refresh(self):
        s = self._session
        while self.list.count():
            w = self.list.takeAt(0).widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self.buttons = {}
        if s is None:
            self.status.setText("Phone menu assistant is off")
            self.prompt.hide()
            self.say_title.hide()
            self.say.hide()
            return
        opts = s.sorted_options()
        live = any(o.live for o in opts)
        if s.on_hold:
            wait = f" · about {s.wait_minutes} min" if s.wait_minutes else ""
            self.status.setText(f"On hold{wait}. Stay on the line; you'll hear when someone answers.")
        elif not opts and s.utterances >= 2:
            self.status.setText("Hearing the menu, but no \u201cpress a number\u201d choices yet. "
                                "If it asks you to say what you need, just speak.")
        elif not opts:
            self.status.setText("Listening for menu options…")
        elif live:
            self.status.setText("Choose an option" + (f" · menu {s.path}" if s.path else ""))
        else:
            self.status.setText("Remembered from earlier calls. Listen to confirm before choosing.")
        if s.prompt is not None:
            p = s.prompt
            end = f", then press {KEY_NAMES.get(p.terminator, p.terminator)}" if p.terminator else ""
            tip = " (sensitive: type it yourself on the keypad)" if p.sensitive else ""
            self.prompt.setText(f"Asked for your {p.what}{end}{tip}")
            self.prompt.show()
        else:
            self.prompt.hide()
        for o in opts:
            self.list.addWidget(self._option(o))
        say = list(getattr(s, "say", []) or [])
        self.say_title.setVisible(bool(say))
        self.say.setVisible(bool(say))
        if say:
            self.say.setText("\n".join(f"\u201c{c[:1].upper() + c[1:]}\u201d" for c in say))
            if not opts and not s.on_hold:
                self.status.setText("This menu understands speech. Say one of these, "
                                    "or describe what you need.")

    def _option(self, o) -> QWidget:
        b = QPushButton()
        b.setProperty("kind", "ivr")
        b.setProperty("person", o.person)
        b.setProperty("live", o.live)
        polish(b)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        h = QHBoxLayout(b)
        h.setContentsMargins(10, 6, 10, 6)
        h.setSpacing(10)
        key = label(o.key, "")
        key.setObjectName("IvrKey")
        key.setFixedWidth(26)
        key.setAlignment(Qt.AlignmentFlag.AlignCenter)
        h.addWidget(key)
        text = o.label[:1].upper() + o.label[1:]
        lbl = ElidedLabel(text)
        lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        key.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        h.addWidget(lbl, 1)
        for shown, text_ in ((o.person, "Person"), (not o.live, "earlier")):
            if shown:
                tag = label(text_, "caption")
                tag.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                h.addWidget(tag)
        b.setMinimumHeight(40)
        b.setAccessibleName(f"Press {KEY_NAMES.get(o.key, o.key)}: {o.label}")
        b.setToolTip(f"Sends {KEY_NAMES.get(o.key, o.key)} to the call")
        b.clicked.connect(lambda _=False, k=o.key: self.ctx.command("dtmf", k))
        self.buttons[o.key] = b
        return b
