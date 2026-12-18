"""IntelligenceEngine: owns the speech model and registers features.

- Voice dialing is registered with core.intelligence.registry only when it's
  enabled in Settings AND the speech engine and model are installed. Until
  then the microphone button stays hidden.
- Model install/remove runs on a worker thread and reports progress.
"""
from __future__ import annotations

import logging
import threading

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from core.intelligence import registry
from intelligence import models
from intelligence.recognizer import VoskProvider
from intelligence.voice_dial import VoiceDial, contact_refs

logger = logging.getLogger(__name__)


class IntelligenceEngine(QObject):
    status_changed = pyqtSignal()
    session_changed = pyqtSignal()                 # phone-menu session started/stopped
    install_progress = pyqtSignal(int, int)        # done, total bytes
    install_finished = pyqtSignal(bool, str)       # ok, message
    _progress = pyqtSignal(int, int)
    _finished = pyqtSignal(bool, str)

    def __init__(self, contacts, state, cfg, models_root=None, parent=None):
        super().__init__(parent)
        self.contacts, self.state, self.cfg = contacts, state, cfg
        self.root = models_root
        self.spec = models.DEFAULT
        self.provider = VoskProvider(models.model_path(self.spec, self.root))
        self._refs = None
        state.contacts_changed.connect(self._drop_refs)
        self.voice = VoiceDial(self.provider, contacts=self._contact_refs,
                               input_device=lambda: self.state.audio.input or "",
                               in_call=lambda: self.state.in_call, parent=self)
        self.voice.save_transcripts = cfg.intelligence.save_transcripts
        self._installing = None
        self.ivr = None                       # IvrSession during a call
        self._set_tap = None                  # audio manager hook, set by the controller
        self._link_rate = lambda: 16000
        self._ivr_store = None
        state.changed.connect(self._on_state)
        self._progress.connect(self.install_progress)
        self._finished.connect(self._on_installed)
        self.apply()

    # ── status ──
    def status(self) -> models.Status:
        return models.status(self.spec, self.root)

    @property
    def installing(self) -> bool:
        return self._installing is not None

    def apply(self):
        """(Un)register features to match the settings and what's installed."""
        ready = self.status().ready
        self.ready = ready
        want = self.cfg.intelligence.voice_dial and ready
        current = registry.voice_provider()
        if want and current is not self.voice:
            registry.set_voice_provider(self.voice)
            logger.info("Voice dialing ready (offline, %s)", self.spec.title)
            QTimer.singleShot(3000, self.voice.warm)     # after startup settles
        elif not want and current is self.voice:
            registry.set_voice_provider(None)
        self.voice.save_transcripts = self.cfg.intelligence.save_transcripts
        self.status_changed.emit()

    def set_option(self, key: str, value: bool):
        setattr(self.cfg.intelligence, key, bool(value))
        if key == "ivr_assist" and not value:
            self.stop_ivr()
        self.apply()

    # ── install / remove ──
    def install(self):
        if self._installing is not None:
            return
        cancel = threading.Event()
        self._installing = cancel

        def run():
            try:
                models.install(self.spec, self.root, progress=lambda d, t: self._progress.emit(d, t),
                               cancel=cancel)
                self._finished.emit(True, "Speech model installed")
            except models.InstallError as e:
                self._finished.emit(False, str(e))
            except OSError as e:
                logger.warning("Speech model download failed: %s", e)
                self._finished.emit(False, "Couldn't download the speech model. Check your connection.")
            except Exception as e:                      # keep the UI informed whatever happens
                logger.exception("Speech model install failed")
                self._finished.emit(False, f"Install failed: {e}")

        threading.Thread(target=run, name="model-install", daemon=True).start()
        self.status_changed.emit()

    def cancel_install(self):
        if self._installing is not None:
            self._installing.set()

    def _on_installed(self, ok: bool, message: str):
        self._installing = None
        self.provider.unload()
        self.apply()
        self.install_finished.emit(ok, message)

    def remove(self):
        if registry.voice_provider() is self.voice:
            registry.set_voice_provider(None)
        self.voice.cancel()
        self.provider.unload()
        models.remove(self.spec, self.root)
        self.apply()

    # ── phone menu assistant ──
    def attach_audio(self, set_tap, link_rate):
        """set_tap(callable | None) installs the decoded-audio tap; link_rate() → Hz."""
        self._set_tap = set_tap
        self._link_rate = link_rate

    def learning_mode(self) -> bool:
        """Developer learning mode (not in the UI): config dev_learning or --ivr-learning."""
        import os
        return bool(getattr(self.cfg.intelligence, "dev_learning", False)
                    or os.environ.get("HANDSFREE_IVR_LEARNING") == "1")

    @staticmethod
    def review_dir():
        from core.config import CONFIG_DIR
        return CONFIG_DIR / "ivr-review"

    def _store(self):
        if self._ivr_store is None and self.cfg.intelligence.learn_menus:
            from core.config import CONFIG_DIR
            from intelligence.ivr_store import IvrStore
            self._ivr_store = IvrStore(CONFIG_DIR / "ivr.db")
        return self._ivr_store

    def _on_state(self, name):
        if name == "call":
            from core.state import CallPhase
            c = self.state.call
            active = c.phase == CallPhase.ACTIVE
            if active and self.ivr is None and self._can_listen():
                self.start_ivr(c.number)
            elif not active and self.ivr is not None and c.phase == CallPhase.IDLE:
                self.stop_ivr()
            elif self.ivr is not None and c.dtmf and len(c.dtmf) > self._dtmf_seen:
                for k in c.dtmf[self._dtmf_seen:]:
                    self.ivr.key_pressed(k)
                self._dtmf_seen = len(c.dtmf)
        elif name == "audio_link" and self.ivr is None and self._can_listen():
            from core.state import CallPhase
            if self.state.call.phase == CallPhase.ACTIVE:
                self.start_ivr(self.state.call.number)

    def _can_listen(self) -> bool:
        return (self.cfg.intelligence.ivr_assist and self._set_tap is not None
                and self.status().ready and bool(self.state.audio_link.get("running", True)))

    def can_read_menu_now(self) -> bool:
        """The call screen may offer 'Read phone menu' for this call."""
        from core.state import CallPhase
        return (getattr(self, "ready", False) and self.ivr is None and self._set_tap is not None
                and self.state.call.phase == CallPhase.ACTIVE)

    def read_menu_now(self):
        """Start the phone menu assistant for the current call only, whatever
        the 'always' setting says."""
        if self.can_read_menu_now():
            logger.info("Phone menu assistant started for this call")
            self.start_ivr(self.state.call.number)

    def start_ivr(self, number: str):
        from core.intelligence import CallPanel
        from intelligence.ivr_session import IvrSession
        rate = int(self._link_rate() or 16000)
        try:
            s = IvrSession(lambda r: self.provider.new(rate=r), number, rate, store=self._store(),
                           learn=self.cfg.intelligence.learn_menus,
                           keep_transcripts=self.cfg.intelligence.save_transcripts,
                           review_dir=self.review_dir() if self.learning_mode() else None,
                           parent=self)
        except Exception:
            logger.exception("Phone menu assistant couldn't start")
            return
        self.ivr = s
        self._dtmf_seen = len(self.state.call.dtmf)
        s.start()
        self._set_tap(s.tap.offer)
        logger.info("Phone menu assistant listening (%d Hz)%s", rate,
                    " — learning mode: saving a review record" if self.learning_mode() else "")
        registry.add_call_panel(CallPanel("ivr", "Phone menu", self._panel_factory,
                                          available=lambda: self.ivr is not None, icon="keypad"))
        self.session_changed.emit()

    def stop_ivr(self):
        s, self.ivr = self.ivr, None
        if s is None:
            return
        if self._set_tap is not None:
            self._set_tap(None)
        s.stop()
        m = s.metrics()
        logger.info("Phone menu assistant: %ss audio, %s× real time, %ss dropped, %d phrases, %d options",
                    m["audio_seconds"], m["realtime_factor"], m["dropped_seconds"],
                    m["utterances"], m["options"])
        self.last_metrics = m
        registry.remove_call_panel("ivr")
        self.session_changed.emit()
        s.deleteLater()

    def _panel_factory(self, ctx):
        from ui.shell.components.ivr_panel import IvrPanel
        return IvrPanel(ctx, self)

    def forget_menus(self) -> int:
        st = self._store()
        return st.forget() if st is not None else 0

    # ── contacts for name matching ──
    def _drop_refs(self):
        self._refs = None

    def _contact_refs(self):
        if self._refs is None:
            self._refs = contact_refs(self.contacts.all(), self.state.region)
        return self._refs
