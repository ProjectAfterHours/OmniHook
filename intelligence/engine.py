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
            # Preload once the phone has connected (and Messages had its turn).
            from core.services.startup import after_phone_connects
            after_phone_connects(self.state, self.voice.warm, self, settle_ms=8000,
                                 name="speech model")
        elif not want and current is self.voice:
            registry.set_voice_provider(None)
        self.voice.save_transcripts = self.cfg.intelligence.save_transcripts
        self.status_changed.emit()

    def set_option(self, key: str, value: bool):
        setattr(self.cfg.intelligence, key, bool(value))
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

    # ── contacts for name matching ──
    def _drop_refs(self):
        self._refs = None

    def _contact_refs(self):
        if self._refs is None:
            self._refs = contact_refs(self.contacts.all(), self.state.region)
        return self._refs
