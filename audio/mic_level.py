"""
How loud the microphone is, for the dictation level meter.

Reads the default microphone (the one Speech Note listens to) with parec,
alongside Speech Note, and keeps only a level number: the audio itself is
never stored or sent anywhere. Runs only while dictating.
"""
from __future__ import annotations

import array
import logging
import math
import shutil
import subprocess
import threading

logger = logging.getLogger(__name__)

RATE = 16000
CHUNK = RATE // 50 * 2          # 20 ms of 16-bit mono
FLOOR_DB, TOP_DB = -50.0, -8.0  # quiet room → empty, loud speech → full


def level_from_samples(samples) -> float:
    """0..1 for a block of 16-bit samples (by its loudness in dB)."""
    if not samples:
        return 0.0
    rms = math.sqrt(sum(x * x for x in samples) / len(samples)) / 32768.0
    if rms <= 0:
        return 0.0
    db = 20 * math.log10(rms)
    return max(0.0, min(1.0, (db - FLOOR_DB) / (TOP_DB - FLOOR_DB)))


class MicLevel:
    def __init__(self):
        self.level = 0.0
        self._proc = None
        self._thread = None

    @staticmethod
    def available() -> bool:
        return bool(shutil.which("parec"))

    def start(self):
        if self._proc is not None or not self.available():
            return
        try:
            self._proc = subprocess.Popen(
                ["parec", "--raw", "--format=s16le", f"--rate={RATE}", "--channels=1",
                 "--latency-msec=40", "--client-name=OmniHook dictation level"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except Exception as e:
            logger.info("Dictation level meter unavailable (%s)", e)
            self._proc = None
            return
        self._thread = threading.Thread(target=self._read, args=(self._proc,),
                                        name="mic-level", daemon=True)
        self._thread.start()

    def _read(self, proc):
        while True:
            data = proc.stdout.read(CHUNK)
            if not data or len(data) < 2:
                break
            a = array.array("h")
            a.frombytes(data[: len(data) // 2 * 2])
            self.level = level_from_samples(a)
        self.level = 0.0

    def stop(self):
        proc, self._proc = self._proc, None
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=1)
            except Exception:
                proc.kill()
        self.level = 0.0
