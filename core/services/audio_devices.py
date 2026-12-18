"""PipeWire/PulseAudio device listing and simple level/test helpers (via pactl/pacat)."""
from __future__ import annotations

import json
import logging
import math
import struct
import subprocess
from dataclasses import dataclass

logger = logging.getLogger(__name__)

# HandsFree's own echo-cancel nodes exist only during calls; never offer them.
_INTERNAL = ("handsfree_ec_sink", "handsfree_ec_source")


@dataclass(frozen=True)
class AudioDevice:
    name: str          # pactl node name ("" = system default)
    description: str


def _pactl_json(kind: str, runner=subprocess.check_output) -> list[dict]:
    try:
        return json.loads(runner(["pactl", "--format=json", "list", kind], text=True, timeout=5))
    except Exception as e:
        logger.debug("pactl %s: %s", kind, e)
        return []


def parse_devices(entries: list[dict], *, sources: bool) -> list[AudioDevice]:
    out = [AudioDevice("", "System default")]
    for d in entries:
        name = d.get("name", "")
        if not name or name in _INTERNAL:
            continue
        if sources and (name.endswith(".monitor") or d.get("monitor_of_sink")):
            continue
        out.append(AudioDevice(name, d.get("description") or name))
    return out


def list_outputs(runner=subprocess.check_output) -> list[AudioDevice]:
    return parse_devices(_pactl_json("sinks", runner), sources=False)


def list_inputs(runner=subprocess.check_output) -> list[AudioDevice]:
    return parse_devices(_pactl_json("sources", runner), sources=True)


def describe(name: str, devices: list[AudioDevice]) -> str:
    for d in devices:
        if d.name == name:
            return d.description
    return name or "System default"


def tone_pcm(freq: float = 660.0, ms: int = 600, rate: int = 16000, volume: float = 0.25) -> bytes:
    """Short sine test tone with 20 ms fades (s16le mono)."""
    n = rate * ms // 1000
    fade = rate // 50
    out = bytearray()
    for i in range(n):
        env = min(1.0, i / fade, (n - i) / fade)
        out += struct.pack("<h", int(32767 * volume * env * math.sin(2 * math.pi * freq * i / rate)))
    return bytes(out)


def play_test_tone(sink: str = "") -> None:
    """Play a short tone on `sink` (non-blocking)."""
    cmd = ["pacat", "--playback", "--raw", "--format=s16le", "--rate=16000", "--channels=1"]
    if sink:
        cmd.append(f"--device={sink}")
    try:
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        p.stdin.write(tone_pcm())
        p.stdin.close()
    except Exception as e:
        logger.warning("Test tone failed: %s", e)


def rms_level(pcm: bytes) -> float:
    """0..1 RMS level of s16le audio."""
    n = len(pcm) // 2
    if n == 0:
        return 0.0
    samples = struct.unpack(f"<{n}h", pcm[: n * 2])
    return min(1.0, math.sqrt(sum(s * s for s in samples) / n) / 32768 * 3)
