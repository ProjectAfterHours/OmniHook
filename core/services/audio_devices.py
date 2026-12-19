"""PipeWire/PulseAudio device listing and simple level/test helpers (via pactl/pacat)."""
from __future__ import annotations

import json
import re
import logging
import math
import struct
import subprocess
from dataclasses import dataclass

from PyQt6.QtCore import QObject, QProcess, QTimer, pyqtSignal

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


class DeviceWatcher(QObject):
    """Keeps the speaker/microphone lists current.

    Runs `pactl subscribe` and refreshes when a sink or source appears or goes
    away (headset unplugged, display asleep, …). Lists are cached, so menus
    open instantly.
    """
    changed = pyqtSignal()

    def __init__(self, parent=None, start: bool = True):
        super().__init__(parent)
        self._outputs: list[AudioDevice] = []
        self._inputs: list[AudioDevice] = []
        self._debounce = QTimer(self, singleShot=True, interval=400)
        self._debounce.timeout.connect(self.refresh)
        self._proc = None
        if start:
            self._proc = QProcess(self)
            self._proc.readyReadStandardOutput.connect(self._on_output)
            self._proc.start("pactl", ["subscribe"])
        self.refresh()

    def _on_output(self):
        data = bytes(self._proc.readAllStandardOutput()).decode(errors="replace")
        if ("on sink #" in data or "on source #" in data) and \
                ("'new'" in data or "'remove'" in data):
            self._debounce.start()

    def refresh(self):
        outs, ins = list_outputs(), list_inputs()
        if (outs, ins) != (self._outputs, self._inputs):
            self._outputs, self._inputs = outs, ins
            self.changed.emit()

    def outputs(self) -> list[AudioDevice]:
        return self._outputs

    def inputs(self) -> list[AudioDevice]:
        return self._inputs

    def stop(self):
        if self._proc is not None:
            self._proc.kill()
            self._proc.waitForFinished(500)
            self._proc = None


def selection_label(selected: str, devices: list[AudioDevice]) -> tuple[str, bool]:
    """(text to show, available) for the chosen device.

    A chosen device that is not present right now is shown as unavailable;
    PipeWire then plays through the system default.
    """
    if not selected:
        default = "System default"
        return default, True
    for d in devices:
        if d.name == selected:
            return d.description, True
    return f"System default ({selected.rsplit('.', 1)[-1]} unavailable)", False


_SUFFIXES = (" Analog Stereo", " Digital Stereo (HDMI)", " Digital Stereo", " Analog Mono",
             " Stereo", " Mono", " Output", " Input")
_CONTROLLER = re.compile(r"^.*?(?:High Definition Audio Controller|HD Audio Controller|"
                         r"Audio Controller|Audio)\s+", re.IGNORECASE)


def short_label(selected: str, devices: list[AudioDevice]) -> str:
    """Short name of the chosen device as people see it ('Studio Display',
    'Built-in Microphone', 'System default')."""
    text, ok = selection_label(selected, devices)
    return friendly_name(text) if ok else text


def friendly_name(description: str) -> str:
    """Short label for a device: 'Studio Display Analog Stereo' → 'Studio Display',
    'Alder Lake PCH-P High Definition Audio Controller Headphones' → 'Built-in Headphones'."""
    d = (description or "").strip()
    if not d:
        return "System default"
    m = _CONTROLLER.match(d)
    if m and m.end() < len(d) and "Controller" in m.group(0):
        rest = d[m.end():]
        d = rest if rest.upper().startswith(("HDMI", "DISPLAYPORT", "S/PDIF")) else "Built-in " + rest
    for suf in _SUFFIXES:
        if d.endswith(suf) and len(d) > len(suf) + 2:
            d = d[: -len(suf)]
            break
    return d.replace("Built-in Stereo Microphone", "Built-in Microphone")
