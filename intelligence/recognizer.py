"""Speech recognizer interface and the offline Vosk implementation."""
from __future__ import annotations

import json
import logging
import threading
from typing import Optional, Protocol

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000


class Recognizer(Protocol):
    """Feed 16 kHz mono s16le PCM; read text back. One utterance per instance."""
    def accept(self, pcm: bytes) -> bool: ...        # True when an utterance ended
    def partial(self) -> str: ...
    def final(self) -> str: ...


class RecognizerProvider(Protocol):
    name: str
    def available(self) -> bool: ...
    def new(self, grammar: Optional[list[str]] = None) -> Recognizer: ...


class _VoskRecognizer:
    def __init__(self, model, grammar, rate=SAMPLE_RATE):
        import vosk
        if grammar:
            self._r = vosk.KaldiRecognizer(model, rate, json.dumps(grammar))
        else:
            self._r = vosk.KaldiRecognizer(model, rate)
        self._r.SetWords(False)
        self._last = ""

    def accept(self, pcm: bytes) -> bool:
        done = bool(self._r.AcceptWaveform(pcm))
        if done:
            self._last = json.loads(self._r.Result()).get("text", "")
        return done

    def partial(self) -> str:
        return json.loads(self._r.PartialResult()).get("partial", "")

    def final(self) -> str:
        text = json.loads(self._r.FinalResult()).get("text", "")
        return text or self._last


class VoskProvider:
    """Loads the model once (about a second for the small model), lazily."""
    name = "Vosk"

    def __init__(self, model_dir):
        self.model_dir = model_dir
        self._model = None
        self._lock = threading.Lock()

    def available(self) -> bool:
        from intelligence import models
        return models.engine_version() is not None and \
            (self.model_dir / "am").is_dir() and (self.model_dir / "conf").is_dir()

    def load(self):
        with self._lock:
            if self._model is None:
                import vosk
                vosk.SetLogLevel(-1)
                logger.info("Loading speech model %s", self.model_dir.name)
                self._model = vosk.Model(str(self.model_dir))
            return self._model

    def new(self, grammar=None, rate: int = SAMPLE_RATE) -> Recognizer:
        return _VoskRecognizer(self.load(), grammar, rate)

    def unload(self):
        with self._lock:
            self._model = None
