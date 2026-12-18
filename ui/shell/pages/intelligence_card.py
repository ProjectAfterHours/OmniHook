"""Settings › Voice & call intelligence: requirements, install/remove, options."""
from __future__ import annotations

from PyQt6.QtWidgets import QHBoxLayout, QProgressBar, QPushButton, QWidget

from ui.shell.widgets import Card, Switch, form_row, hline, label


class IntelligenceCard(Card):
    def __init__(self, ctx, engine, parent=None):
        super().__init__("Voice & call intelligence", parent=parent)
        self.ctx, self.engine = ctx, engine
        opts = ctx.cfg.intelligence
        self.body.addWidget(label(
            "Runs entirely on this computer. Nothing you say or hear is recorded or sent "
            "anywhere.", "muted", wrap=True))

        # requirements
        self.engine_lbl = label("", "")
        self.body.addWidget(form_row("Speech engine", self.engine_lbl,
                                     "Vosk, an offline speech recognizer (Apache License 2.0)"))
        self.body.addWidget(hline())
        model_box = QWidget()
        mh = QHBoxLayout(model_box)
        mh.setContentsMargins(0, 0, 0, 0)
        mh.setSpacing(8)
        self.model_lbl = label("", "")
        self.bar = QProgressBar()
        self.bar.setFixedWidth(140)
        self.bar.setTextVisible(False)
        self.install_btn = QPushButton()
        self.install_btn.clicked.connect(self._install_clicked)
        mh.addWidget(self.model_lbl)
        mh.addWidget(self.bar)
        mh.addWidget(self.install_btn)
        self.model_row = form_row("Speech model", model_box, "")
        self.body.addWidget(self.model_row)
        self.message = label("", "caption", wrap=True)
        self.message.hide()
        self.body.addWidget(self.message)
        self.body.addWidget(hline())

        self.voice = self._switch("Voice dialing", opts.voice_dial, "voice_dial",
                                  "Press the microphone in the dialer and say a name or number. "
                                  "You always confirm before anything is dialled.")
        self.body.addWidget(hline())
        self.ivr = self._switch("Read phone menus on every call", opts.ivr_assist, "ivr_assist",
                                "Listens to automated menus (\u201cpress 1 for billing\u201d) and shows "
                                "the choices as buttons. When this is off, use \u201cRead phone menu\u201d "
                                "on the call screen for one call. Only the other side is heard.")
        self.body.addWidget(hline())
        self.learn = self._switch("Remember phone menus", opts.learn_menus, "learn_menus",
                                  "Keeps the menu choices for each number you call, on this computer")
        self.body.addWidget(hline())
        self.save = self._switch("Keep what was heard in the log", opts.save_transcripts,
                                 "save_transcripts",
                                 "Off: transcripts are used and immediately discarded")
        engine.status_changed.connect(self.refresh)
        engine.install_progress.connect(self._progress)
        engine.install_finished.connect(self._finished)
        self.refresh()

    def _switch(self, title, on, key, hint):
        s = Switch()
        s.setAccessibleName(title)
        s.setChecked(on)
        s.toggled.connect(lambda v, k=key: self._set(k, v))
        self.body.addWidget(form_row(title, s, hint))
        return s

    def _set(self, key, value):
        self.engine.set_option(key, value)
        self.ctx.command("intelligence_option", key, bool(value))

    def _say(self, text: str):
        self.message.setText(text)
        self.message.setVisible(bool(text))

    def refresh(self):
        st = self.engine.status()
        self.engine_lbl.setText(f"Installed (Vosk {st.engine})" if st.engine
                                else "Not installed: run  pip install vosk  in HandsFree's environment")
        installing = self.engine.installing
        self.bar.setVisible(installing)
        if installing:
            self.model_lbl.setText("Downloading…")
            self.install_btn.setText("Cancel")
        elif st.model:
            self.model_lbl.setText(f"{self.engine.spec.title} · {st.model_mb} MB")
            self.install_btn.setText("Remove")
        else:
            self.model_lbl.setText("Not installed")
            self.install_btn.setText(f"Install ({self.engine.spec.approx_mb} MB download)")
        self.install_btn.setEnabled(bool(st.engine) or st.model)
        ready = st.ready
        for sw in (self.voice, self.ivr):
            sw.setEnabled(ready)
        self.voice.setToolTip("" if ready else "Install the speech model first")
        self.ivr.setToolTip("" if ready else "Install the speech model first")

    def _install_clicked(self):
        if self.engine.installing:
            self.engine.cancel_install()
        elif self.engine.status().model:
            self.engine.remove()
            self._say("Speech model removed. Voice features are off until you install it again.")
        else:
            self._say("")
            self.bar.setRange(0, 0)
            self.engine.install()

    def _progress(self, done, total):
        if total:
            self.bar.setRange(0, total)
            self.bar.setValue(done)
            self.model_lbl.setText(f"Downloading… {done // 1_000_000} of {total // 1_000_000} MB")

    def _finished(self, ok, message):
        self._say(message if not ok else "Speech model installed. Voice dialing is ready.")
        self.refresh()
