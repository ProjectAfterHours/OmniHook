"""
GNOME "Do Not Disturb" (the switch in the notifications menu).

GNOME stores it as org.gnome.desktop.notifications show-banners = false.
Read it when a call comes in; on other desktops (no such setting, no
gsettings) it counts as off, so calls ring as usual.
"""
from __future__ import annotations

import logging
import shutil
import subprocess

from PyQt6.QtCore import QObject, QProcess, pyqtSignal

logger = logging.getLogger(__name__)

_SCHEMA = "org.gnome.desktop.notifications"
_KEY = "show-banners"


def _gsettings():
    return shutil.which("gsettings")


def do_not_disturb() -> bool:
    """True when GNOME's Do Not Disturb is on."""
    exe = _gsettings()
    if not exe:
        return False
    try:
        r = subprocess.run([exe, "get", _SCHEMA, _KEY], capture_output=True, text=True, timeout=1.5)
    except (OSError, subprocess.SubprocessError) as e:
        logger.debug("Couldn't read Do Not Disturb: %s", e)
        return False
    return r.returncode == 0 and r.stdout.strip() == "false"


class DndWatcher(QObject):
    """Follows GNOME's Do Not Disturb as it's switched on and off
    (`gsettings monitor`, no polling). `on` is the current value."""

    changed = pyqtSignal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.on = do_not_disturb()
        self._proc = None
        exe = _gsettings()
        if not exe:
            return
        from PyQt6.QtCore import QCoreApplication
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.stop)
        self._proc = QProcess(self)
        self._proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self._proc.readyReadStandardOutput.connect(self._read)
        self._proc.start(exe, ["monitor", _SCHEMA, _KEY])

    def _read(self):
        text = bytes(self._proc.readAllStandardOutput()).decode(errors="ignore")
        for line in text.splitlines():
            if ":" not in line:
                continue
            on = line.split(":", 1)[1].strip() == "false"      # banners off = DND on
            if on != self.on:
                self.on = on
                logger.info("Do Not Disturb %s", "on" if on else "off")
                self.changed.emit(on)

    def stop(self):
        if self._proc is not None and self._proc.state() != QProcess.ProcessState.NotRunning:
            self._proc.kill()
            self._proc.waitForFinished(500)
