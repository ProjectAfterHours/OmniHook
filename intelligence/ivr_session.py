"""Phone menu assistant for one call.

Listens only to the other side (decoded SCO audio via PcmTap), recognizes
offline on a worker thread, and publishes menu options. It never presses
keys by itself: options are buttons the user clicks. Transcripts are
discarded right after parsing unless the user turned on keeping them.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Callable, Optional

from PyQt6.QtCore import QObject, pyqtSignal

from intelligence.ivr import Heard, InputPrompt, MenuOption, analyse
from intelligence.tap import PcmTap, TapWorker

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class OptionView:
    key: str
    label: str
    person: bool
    live: bool                 # heard on this call (False = remembered from before)
    repeat: bool = False


class IvrSession(QObject):
    changed = pyqtSignal()
    caption_changed = pyqtSignal()       # live "what it hears" line (on screen only)
    _heard = pyqtSignal(str)
    _partial = pyqtSignal(str)

    def __init__(self, recognizer_factory: Callable, number: str, rate: int,
                 store=None, learn: bool = True, keep_transcripts: bool = False,
                 review_dir=None, parent=None):
        super().__init__(parent)
        self.number, self.rate = number, rate
        # Learning mode: a timeline of what was heard, what was read from it and
        # which keys were pressed, written to review_dir when the call ends.
        self.review_dir = review_dir
        self.review: list[dict] = []
        self._wall_start = time.time()
        self.store, self.learn, self.keep = store, learn, keep_transcripts
        self.path = ""
        self.options: dict[str, OptionView] = {}
        self.prompt: Optional[InputPrompt] = None
        self.on_hold = False
        self.wait_minutes: Optional[int] = None
        self.utterances = 0
        self.caption = ""                # last thing heard, digit runs removed
        self.say: list[str] = []         # spoken choices offered ("you can say …")
        from collections import deque
        self._recent = deque(maxlen=self.CONTEXT_PHRASES)
        self._last_partial_at = 0.0
        self.started = time.monotonic()
        self.tap = PcmTap(rate=rate)
        self._rec = recognizer_factory(rate)
        self._worker = TapWorker(self.tap, self._feed, name="ivr-listener")
        self._heard.connect(self._on_heard)
        self._partial.connect(self._on_partial)
        self._load_known()

    # lifecycle
    def start(self):
        self._worker.start()

    def stop(self):
        self.tap.enabled = False
        self._worker.stop()
        self.tap.clear()
        if self.review_dir is not None and self.caption:
            self.review.append({"t": self._t(), "last_caption": self.caption})
        self._write_review()

    def _t(self) -> float:
        return round(time.monotonic() - self.started, 1)

    def _write_review(self):
        if self.review_dir is None or not self.review:
            return
        import json
        from pathlib import Path
        try:
            d = Path(self.review_dir)
            d.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y-%m-%d_%H%M%S", time.localtime(self._wall_start))
            digits = "".join(c for c in self.number if c.isdigit()) or "unknown"
            rec = {"version": 1, "number": self.number,
                   "started": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(self._wall_start)),
                   "metrics": self.metrics(), "events": self.review,
                   "final_options": [[o.key, o.label, o.live] for o in self.sorted_options()]}
            p = d / f"{stamp}_{digits}.json"
            p.write_text(json.dumps(rec, indent=1))
            logger.info("Learning mode: saved phone menu review (%d events)", len(self.review))
        except Exception:
            logger.exception("Couldn't save phone menu review")

    # worker thread
    def _feed(self, pcm: bytes):
        if self._rec.accept(pcm):
            text = self._rec.final()
            if text:
                self._heard.emit(text)
        else:
            now = time.monotonic()
            if now - self._last_partial_at > 0.4:
                self._last_partial_at = now
                p = self._rec.partial()
                if p:
                    self._partial.emit(p)

    # main thread
    CONTEXT_PHRASES = 2            # earlier phrases read together with the new one

    def _context(self, text: str) -> str:
        """A menu is often split across phrase breaks ("…three shipment status"
        | "four billing…"): read the new text together with the last few."""
        from intelligence.ivr import BREAK
        return f" {BREAK} ".join(list(self._recent) + [text])

    def _on_heard(self, text: str):
        self.utterances += 1
        self._set_caption(text)
        if self.keep:
            logger.info("Menu heard: %r", text)
        h = analyse(text)                              # prompt / hold from this phrase
        ctx = analyse(self._context(text))
        if len(ctx.options) > len(h.options):
            h.options = ctx.options
        if len(ctx.say) > len(h.say):
            h.say = ctx.say
        if self.review_dir is not None:
            from intelligence.ivr import redact
            self.review.append({"t": self._t(), "heard": redact(text),
                                "read": [[o.key, o.label] for o in h.options],
                                "prompt": h.prompt.what if h.prompt else None,
                                "hold": h.on_hold, "wait_minutes": h.wait_minutes,
                                "say": h.say})
        self._recent.append(text)
        self.apply(h)

    def apply(self, h: Heard, learn: bool = True):
        changed = False
        if h.options:
            before = {k: (o.label, o.live) for k, o in self.options.items()}
            for o in h.options:
                self.options[o.key] = OptionView(o.key, o.label, o.person, True, o.repeat)
            changed = before != {k: (o.label, o.live) for k, o in self.options.items()}
            if learn and self.learn and self.store is not None and self.number:
                try:
                    self.store.remember(self.number, self.path, h.options)
                except Exception:
                    logger.exception("Couldn't save phone menu")
        if h.say and h.say != self.say:
            self.say, changed = list(h.say), True
        if h.prompt is not None:
            self.prompt, changed = h.prompt, True
        if h.on_hold != self.on_hold and (h.on_hold or h.options):
            self.on_hold, changed = h.on_hold, True
        if h.wait_minutes is not None:
            self.wait_minutes, changed = h.wait_minutes, True
        if changed:
            self.changed.emit()

    def _on_partial(self, text: str):
        """A phrase still being spoken: long menus may not pause for a long
        time, so show options as they're read (saved once the phrase ends)."""
        self._set_caption(text)
        ctx = analyse(self._context(text))
        if ctx.options or ctx.say:
            self.apply(Heard(options=ctx.options, say=ctx.say), learn=False)

    def _set_caption(self, text: str):
        from intelligence.ivr import redact
        c = redact(text.strip())
        if c and c != self.caption:
            self.caption = c
            self.caption_changed.emit()

    def key_pressed(self, key: str):
        """The user pressed a key: if it picked a menu option, a new menu follows."""
        if self.review_dir is not None:
            o = self.options.get(key)
            self.review.append({"t": self._t(), "pressed": key,
                                "shown_as": o.label if o else None,
                                "caption": self.caption})
        if key in self.options and not self.options[key].repeat:
            self._recent.clear()          # a new menu starts; don't mix in the old one
            self.say = []
            self.path = f"{self.path}>{key}" if self.path else key
            self.options = {}
            self.prompt = None
            self._load_known()
            self.changed.emit()
        elif self.prompt is not None and key == (self.prompt.terminator or "#"):
            self.prompt = None
            self.changed.emit()

    def _load_known(self):
        if self.store is None or not self.number:
            return
        try:
            from intelligence.ivr import _is_filler
            for k in self.store.known(self.number, self.path):
                if _is_filler(k.label):
                    continue           # learned before filler was filtered ("sorry")
                self.options.setdefault(k.key, OptionView(k.key, k.label, k.person, False))
        except Exception:
            logger.exception("Couldn't read phone menus")

    def sorted_options(self) -> list[OptionView]:
        order = {str(i): i for i in range(10)}
        return sorted(self.options.values(), key=lambda o: (order.get(o.key, 20 if o.key == "*" else 21)))

    def metrics(self) -> dict:
        audio = self._worker.audio_seconds
        return {"audio_seconds": round(audio, 1),
                "realtime_factor": round(self._worker.busy_seconds / audio, 3) if audio else None,
                "dropped_seconds": round(self.tap.dropped / (self.rate * 2), 2),
                "utterances": self.utterances,
                "options": len(self.options)}
