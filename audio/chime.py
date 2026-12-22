"""
Short chimes for dictation: two notes going up when listening starts, going
down when it stops. Made here (tiny WAV files in OmniHook's cache) and played
with paplay, so they need no sound theme.
"""
from __future__ import annotations

import logging
import math
import shutil
import struct
import subprocess
import wave
from pathlib import Path

logger = logging.getLogger(__name__)

RATE = 44100
NOTE_S = 0.085
VOLUME = 0.28
CACHE = Path.home() / ".cache" / "omnihook"
NOTES = {"start": (880.0, 1318.5), "stop": (1318.5, 880.0)}    # A5 → E6, and back


def _samples(freqs) -> bytes:
    out = bytearray()
    n = int(RATE * NOTE_S)
    for f in freqs:
        for i in range(n):
            t = i / RATE
            env = min(1.0, i / (RATE * 0.004)) * math.exp(-t * 18)   # quick attack, bell decay
            v = VOLUME * env * (math.sin(2 * math.pi * f * t) + 0.25 * math.sin(4 * math.pi * f * t))
            out += struct.pack("<h", int(max(-1.0, min(1.0, v)) * 32767))
    return bytes(out)


def path(name: str) -> Path:
    p = CACHE / f"dictation-{name}.wav"
    if not p.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        with wave.open(str(p), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(_samples(NOTES[name]))
    return p


_last: dict[str, float] = {}


def play(name: str) -> None:
    """Play "start" or "stop" without waiting for it. The same chime asked for
    twice within half a second (two mic buttons on one listener) plays once."""
    import time
    now = time.monotonic()
    if now - _last.get(name, -1.0) < 0.5:
        return
    _last[name] = now
    if not shutil.which("paplay"):
        return
    try:
        subprocess.Popen(["paplay", "--client-name=OmniHook", str(path(name))],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        logger.info("Dictation chime not played (%s)", e)
