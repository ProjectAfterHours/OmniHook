"""Phone screen: show the phone's screen in a window with scrcpy.

Optional. Needs scrcpy and adb (Ubuntu packages `scrcpy` and `adb`) and the
phone plugged in by USB with USB debugging allowed for this computer. Nothing
is installed on the phone: scrcpy copies a small helper for the session and
removes it when it stops. Sound isn't forwarded (--no-audio), so it never
gets in the way of calls, which OmniHook carries over Bluetooth.

`check()` is pure apart from the `run`/`which` it is given, so it can be
tested without a phone. PhoneScreen (Qt) runs the check off the UI thread and
owns the scrcpy process.
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import threading
from dataclasses import dataclass, field
from typing import Callable, Optional

from PyQt6.QtCore import QObject, QProcess, pyqtSignal

logger = logging.getLogger(__name__)

# States, in the order a user meets them
NO_TOOLS = "no_tools"          # scrcpy or adb isn't installed
NO_PHONE = "no_phone"          # nothing plugged in with USB debugging on
UNAUTHORIZED = "unauthorized"  # plugged in, "Allow USB debugging?" not accepted yet
OFFLINE = "offline"            # adb sees it but can't talk to it (replug)
READY = "ready"
CHECKING = "checking"
OPEN = "open"                  # the window is showing

INSTALL = "sudo apt install scrcpy adb"


@dataclass
class Status:
    state: str = CHECKING
    model: str = ""                     # "Pixel 10 Pro"
    serial: str = ""
    missing: list = field(default_factory=list)
    error: str = ""                     # last failure to show the user
    plugged: bool = False               # a phone is on USB (with or without debugging)

    # The set-up checklist, one answer per step: True, False, or None (can't
    # tell yet because an earlier step isn't done).
    @property
    def steps(self) -> dict:
        tools = not self.missing and self.state != CHECKING
        if self.state == CHECKING:
            return {"tools": None, "plugged": None, "debugging": None, "allowed": None}
        if not tools:
            return {"tools": False, "plugged": None, "debugging": None, "allowed": None}
        adb_sees = self.state in (READY, UNAUTHORIZED, OFFLINE, OPEN)
        plugged = adb_sees or self.plugged
        return {"tools": True,
                "plugged": plugged,
                "debugging": adb_sees if plugged else None,
                "allowed": (self.state in (READY, OPEN)) if adb_sees else None}


# USB vendor IDs of phone makers, to tell "plugged in, USB debugging off"
# apart from "not plugged in" (adb sees neither).
PHONE_VENDORS = {"18d1", "04e8", "22b8", "2a70", "2717", "1004", "0fce", "0bb4", "12d1",
                 "05c6", "2ae5", "1949", "0b05", "17ef", "2916", "19d2", "1bbb", "2d95",
                 "29a9", "2b4c", "2a45", "0e8d", "1ebf"}


def usb_vendors() -> set:
    from pathlib import Path
    out = set()
    for f in Path("/sys/bus/usb/devices").glob("*/idVendor"):
        try:
            out.add(f.read_text().strip().lower())
        except OSError:
            pass
    return out


def _run(cmd: list, timeout: float = 8.0) -> str:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout


def parse_devices(out: str) -> list[dict]:
    """`adb devices -l` → [{serial, state, model}]."""
    found = []
    for line in out.splitlines():
        line = line.strip()
        if not line or line.startswith(("List of devices", "*")):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        info = dict(p.split(":", 1) for p in parts[2:] if ":" in p)
        found.append({"serial": parts[0], "state": parts[1],
                      "model": info.get("model", "").replace("_", " ")})
    return found


def check(run: Callable[[list], str] = _run,
          which: Callable[[str], Optional[str]] = shutil.which,
          vendors: Callable[[], set] = usb_vendors) -> Status:
    plugged = bool(vendors() & PHONE_VENDORS)
    missing = [t for t in ("scrcpy", "adb") if not which(t)]
    if missing:
        return Status(NO_TOOLS, missing=missing, plugged=plugged)
    try:
        devs = parse_devices(run(["adb", "devices", "-l"]))
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning("Phone screen: adb failed: %s", e)
        return Status(NO_PHONE, plugged=plugged,
                      error="adb didn't answer. Unplug the phone and plug it in again.")
    # Wireless connections and emulators look like host:port or emulator-N;
    # prefer a USB phone, but take whatever is ready.
    for want in ("device", "unauthorized", "offline"):
        for d in devs:
            if d["state"] == want:
                state = {"device": READY, "unauthorized": UNAUTHORIZED, "offline": OFFLINE}[want]
                return Status(state, model=d["model"], serial=d["serial"], plugged=True)
    return Status(NO_PHONE, plugged=plugged)


def command(st: Status) -> list:
    title = st.model or "Phone screen"
    return ["scrcpy", "--serial", st.serial, "--no-audio", "--stay-awake",
            "--window-title", title]


class PhoneScreen(QObject):
    """Checks for the phone and opens/closes the scrcpy window."""
    changed = pyqtSignal()
    _checked = pyqtSignal(object)

    def __init__(self, checker: Callable[[], Status] = check, parent=None):
        super().__init__(parent)
        self._checker = checker
        self.status = Status()
        self._open_after_check = False
        self._busy = False
        self.proc: Optional[QProcess] = None
        self._checked.connect(self._on_checked)

    @property
    def is_open(self) -> bool:
        return self.proc is not None and self.proc.state() != QProcess.ProcessState.NotRunning

    def refresh(self, open_when_ready: bool = False):
        """Check in the background; optionally open the window if it's ready."""
        self._open_after_check = self._open_after_check or open_when_ready
        if self.is_open:
            self._open_after_check = False
            return
        if self._busy:
            return
        self._busy = True
        threading.Thread(target=lambda: self._checked.emit(self._checker()),
                         name="phone-screen-check", daemon=True).start()

    def _on_checked(self, st: Status):
        self._busy = False
        self.status = st
        want, self._open_after_check = self._open_after_check, False
        if want and st.state == READY:
            self.open()
            return
        self.changed.emit()

    def open(self):
        if self.is_open or self.status.state != READY:
            return
        p = QProcess(self)
        p.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        p.finished.connect(self._on_finished)
        p.errorOccurred.connect(lambda e: self._on_finished(-1, None))
        cmd = command(self.status)
        self.proc = p
        self._tail = ""
        p.readyRead.connect(self._read)
        p.start(cmd[0], cmd[1:])
        logger.info("Phone screen: opened (%s)", self.status.model or "phone")
        self.status.state = OPEN
        self.status.error = ""
        self.changed.emit()

    def _read(self):
        if self.proc is not None:
            self._tail = (self._tail + bytes(self.proc.readAll()).decode("utf-8", "replace"))[-2000:]

    def close(self):
        if self.is_open:
            self._closing = True
            self.proc.terminate()
            if not self.proc.waitForFinished(2000):
                self.proc.kill()

    def _on_finished(self, code, _status):
        p, self.proc = self.proc, None
        if p is None:
            return
        err = ""
        if code not in (0, None) and not getattr(self, "_closing", False):
            lines = [l for l in self._tail.splitlines() if "ERROR" in l or "error" in l]
            err = (lines[-1].split("ERROR:", 1)[-1].strip() if lines
                   else "The phone screen closed unexpectedly.")
            logger.warning("Phone screen: scrcpy exited %s", code)
        else:
            logger.info("Phone screen: closed")
        self._closing = False
        p.deleteLater()
        self.status.error = err
        self.status.state = READY
        self.changed.emit()
        self.refresh()                       # the phone may have been unplugged
