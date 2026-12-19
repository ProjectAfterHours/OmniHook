"""Voice dialing provider: push-to-talk → transcript → DialIntent.

Never dials: the intent fills the number entry and the call button reads
"Confirm call". Runs recognition on a worker thread; results come back to
the Qt thread through signals. Nothing is recorded; transcripts are only
logged at debug level and only when "Save voice transcripts" is on.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Optional

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from core.intelligence import DialIntent, VoiceState
from intelligence import intents, mic

logger = logging.getLogger(__name__)


class VoiceDial(QObject):
    state_changed = pyqtSignal(object)        # VoiceState
    intent = pyqtSignal(object)               # DialIntent
    partial = pyqtSignal(str)
    _done = pyqtSignal(str)
    _opened = pyqtSignal()

    def __init__(self, provider, contacts: Callable[[], list], input_device: Callable[[], str],
                 in_call: Callable[[], bool], listen=mic.listen, parent=None):
        """provider: RecognizerProvider; contacts() -> [ContactRef];
        input_device() -> PulseAudio source name ("" = default)."""
        super().__init__(parent)
        self._provider = provider
        self._contacts = contacts
        self._input = input_device
        self._in_call = in_call
        self._listen = listen
        self._cancel: Optional[threading.Event] = None
        self._thread: Optional[threading.Thread] = None
        self.state = VoiceState.READY
        self.save_transcripts = False
        self.last_transcript = ""
        self._done.connect(self._on_done)
        self._opened.connect(self._on_opened)
        self._reset = QTimer(self, singleShot=True, interval=4000)
        self._reset.timeout.connect(lambda: self._set(VoiceState.READY))

    # VoiceDialProvider protocol
    def available(self) -> bool:
        return self._provider.available() and mic.available()

    def start(self) -> None:
        if self.state in (VoiceState.STARTING, VoiceState.LISTENING, VoiceState.PROCESSING):
            self.cancel()
            return
        if self._in_call():
            # The microphone belongs to the call; in-call voice commands are
            # a separate, opt-in feature.
            self._set(VoiceState.FAILED)
            self._reset.start()
            return
        self._reset.stop()
        self._cancel = threading.Event()
        self._set(VoiceState.STARTING)
        cancel, device = self._cancel, self._input()
        self._thread = threading.Thread(target=self._run, args=(cancel, device),
                                        name="voice-dial", daemon=True)
        self._thread.start()

    def _on_opened(self):
        if self.state == VoiceState.STARTING:
            self._set(VoiceState.LISTENING)

    def warm(self) -> None:
        """Load the speech model in the background so the first use starts
        listening at once (loading on first click delayed the microphone)."""
        load = getattr(self._provider, "load", None)
        if load is None:
            return

        def run():
            try:
                load()
            except Exception:
                logger.exception("Couldn't preload the speech model")
        threading.Thread(target=run, name="voice-warm", daemon=True).start()

    def cancel(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
        self._set(VoiceState.READY)

    # worker
    def _run(self, cancel, device):
        try:
            rec = self._provider.new()
            kw = {}
            if self._listen is mic.listen or getattr(self._listen, "supports_on_open", False):
                kw["on_open"] = lambda: (not cancel.is_set()) and self._opened.emit()
            else:
                self._opened.emit()          # test listeners: no real microphone
            text = self._listen(rec, device=device, cancel=cancel,
                                on_partial=lambda p: self.partial.emit(p), **kw)
        except Exception:
            logger.exception("Voice recognition failed")
            text = None
        if not cancel.is_set():
            self._done.emit("\x00" if text is None else text)

    def _on_done(self, text: str):
        if text == "\x00":
            self._set(VoiceState.FAILED)
            self._reset.start()
            return
        self._set(VoiceState.PROCESSING)
        self.last_transcript = text
        if self.save_transcripts:
            logger.info("Voice: %r", text)
        result = self.interpret(text)
        if result is None:
            self._set(VoiceState.FAILED)
            self._reset.start()
            return
        self._set(VoiceState.CHOOSE_CONTACT if result.candidates else VoiceState.CONFIRM)
        self.intent.emit(result)
        self._reset.start()

    def interpret(self, text: str) -> Optional[DialIntent]:
        contacts = self._contacts()
        p = intents.parse(text, contacts)
        if p.kind == "number":
            return DialIntent(number=p.number, transcript=text)
        if p.kind != "contact":
            return None
        one, candidates = intents.resolve(p)
        if one is not None:
            number, label, exact = intents.pick_number(one, p.number_type)
            if not number:
                return None
            note = "" if exact or not p.number_type else \
                f"No {p.number_type.lower()} number; using {label or 'their number'}"
            return DialIntent(number=number, contact_id=one.contact_id, transcript=text,
                              label=label, note=note)
        return DialIntent(candidates=tuple(c.contact_id for c in candidates), transcript=text,
                          query=p.name_query)

    def _set(self, state):
        if state != self.state:
            self.state = state
            self.state_changed.emit(state)


def contact_refs(contacts, region) -> list:
    """ContactStore contacts → ContactRef list for name matching."""
    from core.services.suggest import phone_entries, preferred_entry
    out = []
    for c in contacts:
        entries = phone_entries(c, region)
        best = preferred_entry(c, region)          # "call Jordan" → the default number
        if best is not None:
            entries = [best] + [e for e in entries if e != best]
        nums = tuple((e.label, e.e164 or e.number) for e in entries)   # unlabeled stays ""
        name = getattr(c, "effective_name", "") or getattr(c, "display_name", "")
        if name and nums:
            out.append(intents.ContactRef(c.id, name, nums, getattr(c, "nickname", "") or ""))
    return out
