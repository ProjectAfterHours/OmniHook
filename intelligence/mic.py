"""Push-to-talk microphone capture for voice commands.

Records 16 kHz mono from the chosen input with PipeWire's PulseAudio layer
(`parec`), only while listening. Audio is passed straight to the recognizer
and never written to disk.
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import threading
import time
from typing import Callable, Optional

from intelligence.recognizer import SAMPLE_RATE

logger = logging.getLogger(__name__)

CHUNK = SAMPLE_RATE * 2 // 10       # 100 ms of s16le mono

_level = 0.0                        # loudness of the last chunk heard, 0..1


def current_level() -> float:
    """How loud the microphone is while listening (0 when not), for the meter.
    Only the loudness is kept; the audio itself goes to the recognizer."""
    return _level


def _measure(data: bytes) -> None:
    global _level
    from array import array
    from audio.mic_level import level_from_samples
    samples = array("h")
    samples.frombytes(data[: len(data) // 2 * 2])
    _level = level_from_samples(samples)


def available() -> bool:
    return shutil.which("parec") is not None


def listen(recognizer, device: str = "", max_seconds: float = 7.0, silence_after_speech: float = 1.2,
           cancel: Optional[threading.Event] = None, on_partial: Optional[Callable[[str], None]] = None,
           popen=subprocess.Popen, on_open: Optional[Callable[[], None]] = None) -> str:
    """Capture until the recognizer ends an utterance, silence, timeout or cancel.

    on_open() runs once the microphone is actually delivering audio, so the UI
    says "Listening" only when speech will be heard."""
    cmd = ["parec", "--raw", "--format=s16le", f"--rate={SAMPLE_RATE}", "--channels=1",
           "--latency-msec=50", "--client-name=OmniHook voice"]
    if device:
        cmd.append(f"--device={device}")
    proc = popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    t0 = time.monotonic()
    started = t0
    last_change = started
    last_partial = ""
    opened = False
    why = "no audio"
    try:
        while True:
            if cancel is not None and cancel.is_set():
                why = "cancelled"
                return ""
            data = proc.stdout.read(CHUNK)
            if not data:
                break
            _measure(data)
            if not opened:
                opened = True
                started = last_change = time.monotonic()   # the 7 s starts now
                logger.info("Voice: microphone open after %.2f s", started - t0)
                if on_open:
                    on_open()
            if recognizer.accept(data):
                why = "end of phrase"
                return recognizer.final()
            p = recognizer.partial()
            now = time.monotonic()
            if p != last_partial:
                last_partial, last_change = p, now
                if on_partial:
                    on_partial(p)
            if last_partial and now - last_change > silence_after_speech:
                why = "silence after speech"
                break
            if now - started > max_seconds:
                why = "time limit, nothing heard" if not last_partial else "time limit"
                break
        return recognizer.final()
    finally:
        global _level
        _level = 0.0
        logger.info("Voice: stopped listening after %.1f s (%s)", time.monotonic() - started, why)
        proc.terminate()
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            proc.kill()
