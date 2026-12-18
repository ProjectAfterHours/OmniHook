"""Non-blocking tap on decoded call audio (what the other side says).

The SCO loop calls `offer(pcm)`. That only appends to a bounded deque
(thread-safe, O(1), no locks, no I/O). If the consumer falls behind, the
oldest audio is dropped and counted; the call audio is never delayed.

Only the remote side is tapped, after decoding and before the speaker, so
your own voice and anything played locally can't trigger anything.
"""
from __future__ import annotations

import collections
import threading
import time
from typing import Callable, Optional


class PcmTap:
    def __init__(self, max_seconds: float = 3.0, rate: int = 16000):
        self.rate = rate
        self._chunks = collections.deque()
        self._bytes = 0
        self._max = int(max_seconds * rate * 2)
        self.offered = 0
        self.dropped = 0
        self._wake = threading.Event()
        self.enabled = True

    # ── producer (SCO thread) ──
    def offer(self, pcm: bytes) -> None:
        if not self.enabled:
            return
        self._chunks.append(pcm)
        self._bytes += len(pcm)
        self.offered += len(pcm)
        while self._bytes > self._max and self._chunks:
            old = self._chunks.popleft()
            self._bytes -= len(old)
            self.dropped += len(old)
        self._wake.set()

    # ── consumer ──
    def read(self, timeout: float = 0.5) -> bytes:
        if not self._chunks:
            self._wake.wait(timeout)
            self._wake.clear()
        out = []
        while self._chunks:
            try:
                c = self._chunks.popleft()
            except IndexError:
                break
            self._bytes -= len(c)
            out.append(c)
        return b"".join(out)

    def clear(self):
        self._chunks.clear()
        self._bytes = 0


class TapWorker:
    """Consumer thread: reads the tap and feeds `sink(pcm)` until stopped."""

    def __init__(self, tap: PcmTap, sink: Callable[[bytes], None], name: str = "call-listener"):
        self.tap, self.sink = tap, sink
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)
        self.busy_seconds = 0.0
        self.audio_seconds = 0.0

    def start(self):
        self._thread.start()

    def stop(self, wait: float = 1.0):
        self._stop.set()
        self.tap._wake.set()
        if self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(wait)

    def _run(self):
        while not self._stop.is_set():
            pcm = self.tap.read(0.3)
            if not pcm:
                continue
            t = time.perf_counter()
            try:
                self.sink(pcm)
            except Exception:
                import logging
                logging.getLogger(__name__).exception("Call listener failed; stopping it")
                return
            self.busy_seconds += time.perf_counter() - t
            self.audio_seconds += len(pcm) / (self.tap.rate * 2)
