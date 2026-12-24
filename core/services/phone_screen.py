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
    message: str = ""                   # a short confirmation to show the user
    plugged: bool = False               # a phone is on USB (with or without debugging)
    wifi: bool = False                  # connected over Wi-Fi rather than USB
    busy: str = ""                      # "Switching to Wi-Fi…" and the like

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
        if self.wifi and self.state in (READY, OPEN):
            return {"tools": True, "plugged": True, "debugging": True, "allowed": True}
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


def is_wifi(serial: str) -> bool:
    """192.168.1.5:5555 (and adb-…._adb-tls-connect._tcp) are network
    connections; USB serials are plain."""
    return ":" in serial or "._tcp" in serial


def check(run: Callable[[list], str] = _run,
          which: Callable[[str], Optional[str]] = shutil.which,
          vendors: Callable[[], set] = usb_vendors,
          connect: str = "") -> Status:
    """`connect`: a remembered Wi-Fi address to try when no phone is ready."""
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
    usb = [d for d in devs if not is_wifi(d["serial"])]
    wifi = [d for d in devs if is_wifi(d["serial"]) and d["state"] == "device"]
    if connect and not any(d["state"] == "device" for d in usb) and not wifi:
        try:
            run(["adb", "connect", connect])
            devs = parse_devices(run(["adb", "devices", "-l"]))
            wifi = [d for d in devs if d["serial"] == connect and d["state"] == "device"]
        except (OSError, subprocess.SubprocessError):
            pass
    # A ready USB phone first (faster), then Wi-Fi, then a USB phone that
    # still needs something. A Wi-Fi connection that has gone stale (phone
    # restarted or left the network) shows as offline: ignore it.
    for d in usb:
        if d["state"] == "device":
            return Status(READY, model=d["model"], serial=d["serial"], plugged=True)
    for d in wifi:
        return Status(READY, model=d["model"], serial=d["serial"], plugged=plugged, wifi=True)
    for want in ("unauthorized", "offline"):
        for d in usb:
            if d["state"] == want:
                state = {"unauthorized": UNAUTHORIZED, "offline": OFFLINE}[want]
                return Status(state, model=d["model"], serial=d["serial"], plugged=True)
    return Status(NO_PHONE, plugged=plugged)


WIFI_PORT = 5555


def wifi_address(serial: str, run: Callable[[list], str] = _run) -> str:
    """The phone's Wi-Fi IPv4 address, read over the USB connection."""
    out = run(["adb", "-s", serial, "shell", "ip", "-f", "inet", "addr", "show", "wlan0"])
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("inet "):
            return line.split()[1].split("/")[0]
    return ""


class SwitchError(Exception):
    pass


def switch_to_wifi(serial: str, run: Callable[[list], str] = _run,
                   sleep: Callable[[float], None] = None) -> str:
    """Make a USB-connected, allowed phone also listen for adb on Wi-Fi
    (`adb tcpip`), connect to it, and return its address ("ip:5555").
    Lasts until the phone restarts or USB debugging is turned off."""
    import time
    sleep = sleep or time.sleep
    ip = wifi_address(serial, run)
    if not ip:
        raise SwitchError("The phone isn't on Wi-Fi. Connect it to the same Wi-Fi as this "
                          "computer and try again.")
    run(["adb", "-s", serial, "tcpip", str(WIFI_PORT)])
    addr = f"{ip}:{WIFI_PORT}"
    for _ in range(8):
        sleep(1.0)
        run(["adb", "connect", addr])
        if any(d["serial"] == addr and d["state"] == "device"
               for d in parse_devices(run(["adb", "devices", "-l"]))):
            return addr
    raise SwitchError("The phone didn't answer over Wi-Fi. Check that it's on the same "
                      "network as this computer.")


def back_to_usb(addr: str, run: Callable[[list], str] = _run):
    """Stop the phone listening on Wi-Fi (it goes back to USB only)."""
    try:
        run(["adb", "-s", addr, "usb"])
    finally:
        run(["adb", "disconnect", addr])


def parse_charging(out: str):
    """`adb shell dumpsys battery` → True (on a charger: AC, USB or wireless,
    charging or already full), False (on battery), None (couldn't tell)."""
    powered = [line.split(":", 1)[1].strip() == "true" for line in out.splitlines()
               if line.strip().split(":", 1)[0] in ("AC powered", "USB powered", "Wireless powered",
                                                    "Dock powered")]
    return any(powered) if powered else None


def read_charging(serial: str, run: Callable[[list], str] = _run):
    try:
        return parse_charging(run(["adb", "-s", serial, "shell", "dumpsys", "battery"]))
    except Exception as e:
        logger.debug("Phone screen: battery not read (%s)", e)
        return None


def command(st: Status) -> list:
    title = st.model or "Phone screen"
    return ["scrcpy", "--serial", st.serial, "--no-audio", "--stay-awake",
            "--window-title", title]


class PhoneScreen(QObject):
    """Checks for the phone and opens/closes the scrcpy window."""
    changed = pyqtSignal()
    _checked = pyqtSignal(object)

    _switched = pyqtSignal(str, str)        # address, error
    charging = pyqtSignal(object)           # True / False / None (unknown)

    RETRY_WIFI_S = 20                       # how often to try the remembered address
    SWITCH_GRACE_S = 10                     # the phone drops off USB for a moment as it switches

    def __init__(self, checker: Callable[..., Status] = check, parent=None,
                 store=None, switcher: Callable = switch_to_wifi,
                 unswitcher: Callable = back_to_usb):
        super().__init__(parent)
        self._checker = checker
        self._store = store                 # QSettings-like; remembers the Wi-Fi address
        self._switcher = switcher
        self._unswitcher = unswitcher
        self._last_try = 0.0
        self._switched_at = 0.0
        self._out_count = 0
        self._switched.connect(self._on_switched)
        self.status = Status()
        self._open_after_check = False
        self._busy = False
        self.proc: Optional[QProcess] = None
        self._checked.connect(self._on_checked)
        # Listeners (watch_charging): adb's device watch, and the phone's
        # battery events. Both sit idle until something changes.
        self._devices_proc: Optional[QProcess] = None
        self._battery_proc: Optional[QProcess] = None
        self._battery_serial = ""
        self._watching = False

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
            # Asked again mid-check (adb reports a phone several times as it
            # connects: "connecting", then "ready"): check once more after,
            # or the last change would be missed.
            self._again = True
            return
        self._busy = True
        self._again = False
        import time
        addr = self.wifi_address
        connect = ""
        if addr and time.monotonic() - self._last_try >= self.RETRY_WIFI_S:
            self._last_try = time.monotonic()
            connect = addr
        threading.Thread(target=lambda: self._checked.emit(self._checker(connect=connect)),
                         name="phone-screen-check", daemon=True).start()

    # ── Wi-Fi ──
    def _settings(self):
        if self._store is None:
            from PyQt6.QtCore import QSettings
            self._store = QSettings("OmniHook", "OmniHook")
        return self._store

    @property
    def wifi_address(self) -> str:
        return self._settings().value("phone_screen/wifi", "") or ""

    def switch_to_wifi(self):
        st = self.status
        if self.status.busy or st.state != READY or st.wifi:
            return
        st.busy, st.error = "Switching to Wi-Fi…", ""
        self.changed.emit()
        serial = st.serial

        def run():
            try:
                self._switched.emit(self._switcher(serial), "")
            except SwitchError as e:
                self._switched.emit("", str(e))
            except Exception as e:              # keep the page informed whatever happens
                logger.warning("Phone screen: switch to Wi-Fi failed: %s", e)
                self._switched.emit("", "Couldn't switch to Wi-Fi. Try again.")

        threading.Thread(target=run, name="phone-screen-wifi", daemon=True).start()

    def _on_switched(self, addr: str, err: str):
        self.status.busy = ""
        if addr:
            self._settings().setValue("phone_screen/wifi", addr)
            self._settings().setValue("phone_screen/unplugged", False)
            logger.info("Phone screen: switched to Wi-Fi")
            import time
            self._switched_at, self._out_count = time.monotonic(), 0
            self.status.error = ""
            self.status.message = "On Wi-Fi now. You can unplug the cable."
        else:
            self.status.error = err
        self.changed.emit()
        self._last_try = 0.0
        self.refresh()

    def stop_wifi(self, quiet: bool = False):
        """Back to USB only: the phone stops listening on Wi-Fi."""
        addr = self.wifi_address or (self.status.serial if self.status.wifi else "")
        self._settings().remove("phone_screen/wifi")
        self._settings().remove("phone_screen/unplugged")
        if self.is_open and self.status.wifi:
            self.close()
        if addr:
            def run():
                try:
                    self._unswitcher(addr)
                except Exception as e:
                    logger.info("Phone screen: back to USB: %s", e)
                st = self._checker()
                if quiet and st.state == READY:
                    st.message = "Plugged in again, so Wi-Fi debugging is off to save battery."
                self._checked.emit(st)
            self._busy = True
            threading.Thread(target=run, name="phone-screen-usb", daemon=True).start()
        logger.info("Phone screen: back to USB only")

    def _on_checked(self, st: Status):
        self._apply_checked(st)
        if getattr(self, "_again", False) and not self._busy:
            self._again = False
            self.refresh()

    def _apply_checked(self, st: Status):
        self._busy = False
        prev = self.status
        addr = self.wifi_address
        usb_ready = st.state == READY and not st.wifi
        if addr:
            store = self._settings()
            unplugged = store.value("phone_screen/unplugged", False, type=bool)
            import time
            settling = time.monotonic() - self._switched_at < self.SWITCH_GRACE_S
            self._out_count = 0 if (st.plugged or settling) else self._out_count + 1
            if self._out_count >= 2 and not unplugged:
                # The cable has come out since the switch: from now on, plugging
                # it back in means "back to USB". Go by the USB device itself, and
                # only once it has stayed gone: the phone drops off USB for about
                # a second while it switches to Wi-Fi.
                store.setValue("phone_screen/unplugged", True)
            elif usb_ready and unplugged:
                # Plugged back in: turn Wi-Fi debugging off to save the battery.
                self._busy = False
                self.status = st
                st.message = "Plugged in again, so Wi-Fi debugging is off to save battery."
                self.stop_wifi(quiet=True)
                self.changed.emit()
                return
            elif usb_ready:
                st.message = "Switched to Wi-Fi. You can unplug the cable now."
        if st.state == prev.state and st.wifi == prev.wifi:
            # Keep what the user was last told until something changes.
            st.error = st.error or prev.error
            st.message = st.message or prev.message
        if self.wifi_address and not st.wifi and st.state != READY and not st.error:
            st.error = ("The Wi-Fi connection was lost: the phone may have restarted or left "
                        "this network. Plug it in once and click Switch to Wi-Fi again.")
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

    # The phone's default Phone app (any brand), opened as from its icon.
    # Not Android's "show call history" request: on a Pixel, Google Contacts
    # answers that one. Phone apps don't offer a link to their Voicemail tab,
    # so this opens the app and the user taps Voicemail.
    OPEN_PHONE_APP = ('d=$(telecom get-default-dialer); '
                      'a=$(cmd package resolve-activity --brief -c android.intent.category.LAUNCHER "$d" '
                      '| tail -n 1); am start -n "$a"')

    def show_phone_app(self) -> bool:
        """The phone's Phone app in the Phone screen window (tap Voicemail)."""
        if self.status.state not in (READY, OPEN) or not self.status.serial:
            return False
        if not self.is_open:
            self.open()
        QProcess.startDetached("adb", ["-s", self.status.serial, "shell", self.OPEN_PHONE_APP])
        logger.info("Phone screen: opened the Phone app for voicemail")
        return True

    # ── listeners ──
    # `adb track-devices` prints whenever a phone connects or disconnects (USB
    # or Wi-Fi): then Phone screen checks again, at once. While adb reaches the
    # phone, `logcat -b events battery_status` prints a line each time charging
    # starts or stops (-T 1: from now on): then the charging state is read.
    # Only battery events are asked for; nothing else from the phone's log.
    BATTERY_EVENTS = ["logcat", "-b", "events", "-v", "raw", "-T", "1", "battery_status:I", "*:S"]
    RESTART_MS = 5_000

    def watch_charging(self) -> None:
        if self._watching:
            return
        self._watching = True
        self._start_devices_watch()
        self.changed.connect(self._follow_battery)
        self._follow_battery()

    def stop_watching(self) -> None:
        self._watching = False
        for p in (self._devices_proc, self._battery_proc):
            if p is not None and p.state() != QProcess.ProcessState.NotRunning:
                p.kill()
                p.waitForFinished(1000)
        self._devices_proc = self._battery_proc = None
        self._battery_serial = ""

    def _start_devices_watch(self):
        from PyQt6.QtCore import QTimer
        if not self._watching or not shutil.which("adb"):
            return
        p = QProcess(self)
        def on_change():
            p.readAllStandardOutput()
            logger.info("Phone screen: adb devices changed; checking")
            self.refresh()

        p.readyReadStandardOutput.connect(on_change)
        p.finished.connect(lambda *_: self._watching and QTimer.singleShot(
            self.RESTART_MS, self._start_devices_watch))
        self._devices_proc = p
        p.start("adb", ["track-devices"])

    def _follow_battery(self):
        """Listen to the reachable phone's battery events (and stop when it isn't)."""
        from PyQt6.QtCore import QTimer
        serial = self.status.serial if self.reachable else ""
        if serial == self._battery_serial:
            if not serial:
                # No phone in reach (also after the listener ended by itself
                # as the cable came out): charging is unknown, so no bolt.
                self.charging.emit(None)
            return
        old, self._battery_proc, self._battery_serial = self._battery_proc, None, serial
        if old is not None and old.state() != QProcess.ProcessState.NotRunning:
            old.kill()
        if not serial or not self._watching:
            if old is not None:
                logger.info("Phone screen: phone out of adb's reach; charging unknown")
            self.charging.emit(None)
            return
        logger.info("Phone screen: listening for battery events")
        p = QProcess(self)

        def on_line():
            p.readAllStandardOutput()
            logger.info("Phone screen: battery event; reading charging")
            self.read_charging()

        def on_end(*_):
            if self._battery_proc is p:
                # Ended by itself: usually the phone left adb (unplugged).
                # Check now; if it's still there, listen again shortly.
                logger.info("Phone screen: battery listener ended; checking the phone")
                self._battery_proc, self._battery_serial = None, ""
                if self._watching:
                    self.refresh()
                    QTimer.singleShot(self.RESTART_MS, self._follow_battery)

        p.readyReadStandardOutput.connect(on_line)
        p.finished.connect(on_end)
        self._battery_proc = p
        p.start("adb", ["-s", serial, *self.BATTERY_EVENTS])
        self.read_charging()                            # the state right now

    def read_charging(self) -> None:
        """In the background; the answer comes as the charging signal. Unknown
        (None) when adb can't reach the phone: Bluetooth doesn't say."""
        if not self.reachable or not self.status.serial:
            self.charging.emit(None)
            return
        serial = self.status.serial
        threading.Thread(target=lambda: self.charging.emit(read_charging(serial)),
                         name="phone-battery", daemon=True).start()

    @property
    def reachable(self) -> bool:
        """adb can talk to the phone (USB or Wi-Fi)."""
        return self.status.state in (READY, OPEN)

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
        if code not in (0, None) and not getattr(self, "_closing", False) and not (
                self.status.wifi and "disconnected" in self._tail.lower()):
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
