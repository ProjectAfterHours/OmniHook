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


def available() -> bool:
    return shutil.which("parec") is not None


def listen(recognizer, device: str = "", max_seconds: float = 7.0, silence_after_speech: float = 1.2,
           cancel: Optional[threading.Event] = None, on_partial: Optional[Callable[[str], None]] = None,
           popen=subprocess.Popen) -> str:
    """Capture until the recognizer ends an utterance, silence, timeout or cancel."""
    cmd = ["parec", "--raw", "--format=s16le", f"--rate={SAMPLE_RATE}", "--channels=1",
           "--latency-msec=50", "--client-name=HandsFree voice"]
    if device:
        cmd.append(f"--device={device}")
    proc = popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    started = time.monotonic()
    last_change = started
    last_partial = ""
    try:
        while True:
            if cancel is not None and cancel.is_set():
                return ""
            data = proc.stdout.read(CHUNK)
            if not data:
                break
            if recognizer.accept(data):
                return recognizer.final()
            p = recognizer.partial()
            now = time.monotonic()
            if p != last_partial:
                last_partial, last_change = p, now
                if on_partial:
                    on_partial(p)
            if last_partial and now - last_change > silence_after_speech:
                break
            if now - started > max_seconds:
                break
        return recognizer.final()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            proc.kill()
