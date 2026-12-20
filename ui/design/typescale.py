"""Text that follows GNOME: the interface font, its size and Large Text.

OmniHook's sizes (tokens.TYPE, list rows, …) are designed for GNOME's
default interface font, 11 pt at text scaling 1.0. GNOME apps grow their
text with the font size and with Settings › Accessibility › Large Text
(text-scaling-factor), so OmniHook scales everything by the same factor:

    factor = text-scaling-factor × (font size / 11)

and uses GNOME's interface font family. A `gsettings monitor` keeps it in
step when either changes, without a restart.
"""
from __future__ import annotations

import re
import shutil
import subprocess

from PyQt6.QtCore import QObject, QProcess, pyqtSignal

BASE_PT = 11.0
LIMITS = (0.8, 2.0)
_KEYS = ("font-name", "text-scaling-factor")

# Current values, read by fs() everywhere text is sized.
_state = {"family": "", "factor": 1.0}


def factor() -> float:
    return _state["factor"]


def family() -> str:
    return _state["family"]


def fs(px: float) -> int:
    """A size designed for GNOME's defaults, scaled for this desktop."""
    return max(1, round(px * _state["factor"]))


def set_text(fam: str, fac: float) -> None:
    _state["family"] = fam
    _state["factor"] = min(max(float(fac), LIMITS[0]), LIMITS[1])


def parse_font(name: str) -> tuple[str, float]:
    """'Inter 11' → ('Inter', 11.0); 'Cantarell Bold 10.5' → ('Cantarell', 10.5)."""
    name = name.strip().strip("'\"")
    m = re.match(r"^(.*?)[\s,]+(\d+(?:\.\d+)?)$", name)
    fam, size = (m.group(1), float(m.group(2))) if m else (name, BASE_PT)
    fam = re.sub(r"\s+(Bold|Italic|Oblique|Light|Medium|Regular|Semi-?Bold|Thin|Heavy|Black)\b.*$",
                 "", fam, flags=re.I).strip()
    return fam, size


def read_gnome(run=subprocess.run) -> tuple[str, float]:
    """GNOME's interface font family and the factor to scale by ('' and 1.0 if unknown)."""
    if not shutil.which("gsettings"):
        return "", 1.0

    def get(key: str) -> str:
        try:
            r = run(["gsettings", "get", "org.gnome.desktop.interface", key],
                    capture_output=True, text=True, timeout=3)
            return (r.stdout or "").strip() if r.returncode == 0 else ""
        except Exception:
            return ""
    fam, pt = parse_font(get("font-name")) if get("font-name") else ("", BASE_PT)
    try:
        scaling = float(get("text-scaling-factor") or 1.0)
    except ValueError:
        scaling = 1.0
    return fam, scaling * (pt / BASE_PT)


class GnomeTextWatcher(QObject):
    """Emits changed() when GNOME's interface font or text scaling changes."""
    changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._proc = None
        if shutil.which("gsettings"):
            self._proc = QProcess(self)
            self._proc.readyReadStandardOutput.connect(self._read)
            self._proc.start("gsettings", ["monitor", "org.gnome.desktop.interface"])

    def _read(self):
        out = bytes(self._proc.readAllStandardOutput()).decode(errors="ignore")
        if any(line.split(":", 1)[0].strip() in _KEYS for line in out.splitlines()):
            self.changed.emit()

    def stop(self):
        if self._proc is not None:
            self._proc.kill()
            self._proc.waitForFinished(500)
