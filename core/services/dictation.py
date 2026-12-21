"""
Dictation for Messages, through Speech Note (net.mkiol.SpeechNote).

Speech Note does the listening and the speech-to-text, offline, on this
computer. OmniHook asks it over D-Bus to "start-listening": Speech Note writes
what was said into its note, and saves the note to its settings file within
a moment. OmniHook reads the new words from there and types them into the
message box.

Not the clipboard: on GNOME (Wayland) an app that isn't the window in front
can't set the clipboard, so Speech Note's "copied to the clipboard" never
arrived. The settings file works the same on Wayland and XWayland.

Nothing is sent anywhere, and no dictated text is written to the log (only
its length). Speech Note is optional: without it the dictation bar stays hidden.
"""
from __future__ import annotations

import logging
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

logger = logging.getLogger(__name__)

APP_ID = "net.mkiol.SpeechNote"
_PATH = "/net/mkiol/SpeechNote"
# Speech Note's settings (the note is "note" in [General]): Flatpak, then a
# native install.
SETTINGS_FILES = (
    Path.home() / ".var/app/net.mkiol.SpeechNote/config/net.mkiol/dsnote/settings.conf",
    Path.home() / ".config/net.mkiol/dsnote/settings.conf",
)

# Speech Note's State property: 3 is idle; 4, 5 and 7 are its listening modes.
IDLE = 3
NOT_CONFIGURED = 1
LISTENING = (4, 5, 7)
# Its TaskState: 3 while it gets the microphone and model ready; after that
# it's really hearing you.
TASK_INITIALIZING = 3

START_WAIT_S = 30          # for Speech Note to start and load its speech model
FINISH_WAIT_S = 4          # after it goes idle, for the note to be saved
MAX_LISTEN_S = 120         # stops by itself after this
POLL_MS = 300

# Speech Note's answer when "Allow external applications to invoke actions"
# is off in its Settings (it is off until turned on).
ACTIONS_OFF = 10
ACTIONS_OFF_HELP = ("Speech Note isn't allowing other apps to start dictation. In Speech Note, "
                    "open Settings and turn on “Allow external applications to invoke actions”.")


def new_part(before: str, now: str) -> str:
    """What was added to Speech Note's note: at the end, or wherever its
    cursor was (the text both have before and after it is left out)."""
    before, now = before or "", now or ""
    if now == before:
        return ""
    i = 0
    while i < len(before) and i < len(now) and before[i] == now[i]:
        i += 1
    j = 0
    while (j < len(before) - i and j < len(now) - i
           and before[len(before) - 1 - j] == now[len(now) - 1 - j]):
        j += 1
    return now[i:len(now) - j].strip()


def read_note() -> Optional[str]:
    """Speech Note's note as saved now (None: no settings file)."""
    from PyQt6.QtCore import QSettings
    for f in SETTINGS_FILES:
        if f.exists():
            v = QSettings(str(f), QSettings.Format.IniFormat).value("note", "")
            return v if isinstance(v, str) else ""
    return None


class SpeechNoteBus:
    """Speech Note's D-Bus interface (the real one; tests use a fake)."""

    def __init__(self):
        self._iface = self._props = None
        try:
            from PyQt6.QtDBus import QDBusConnection, QDBusInterface
            self._bus = QDBusConnection.sessionBus()
            self._QDBusInterface = QDBusInterface
        except Exception:                     # pragma: no cover - QtDBus missing
            self._bus = None

    def installed(self) -> bool:
        if self._bus is None or not self._bus.isConnected():
            return False
        if shutil.which("dsnote"):
            return True
        try:
            from PyQt6.QtDBus import QDBusInterface
            d = QDBusInterface("org.freedesktop.DBus", "/org/freedesktop/DBus",
                               "org.freedesktop.DBus", self._bus)
            r = d.call("ListActivatableNames")
            return APP_ID in (r.arguments()[0] if r.arguments() else [])
        except Exception:
            return False

    def running(self) -> bool:
        try:
            return bool(self._bus.interface().isServiceRegistered(APP_ID).value())
        except Exception:
            return False

    def launch(self) -> None:
        """Start Speech Note in its tray icon (no window)."""
        cmd = (["dsnote", "--start-in-tray"] if shutil.which("dsnote")
               else ["flatpak", "run", APP_ID, "--start-in-tray"])
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)

    def _i(self):
        if self._iface is None or not self._iface.isValid():
            self._iface = self._QDBusInterface(APP_ID, _PATH, APP_ID, self._bus)
            self._iface.setTimeout(2000)
        return self._iface

    def note(self) -> Optional[str]:
        try:
            return read_note()
        except Exception:
            return None

    def state(self) -> Optional[int]:
        if not self.running():
            return None                       # asking would start it with a window
        try:
            if self._props is None:
                self._props = self._QDBusInterface(APP_ID, _PATH,
                                                   "org.freedesktop.DBus.Properties", self._bus)
                self._props.setTimeout(2000)
            r = self._props.call("Get", APP_ID, "State")
            args = r.arguments()
            return int(args[0]) if args and not r.errorMessage() else None
        except Exception:
            return None

    def task_state(self) -> Optional[int]:
        if not self.running() or self._props is None:
            return None
        try:
            r = self._props.call("Get", APP_ID, "TaskState")
            args = r.arguments()
            return int(args[0]) if args and not r.errorMessage() else None
        except Exception:
            return None

    def invoke(self, action: str) -> int:
        """0 when Speech Note took it; its error code (or -1: no answer) if not."""
        try:
            r = self._i().call("InvokeAction", action, {})
            if r.errorMessage():
                return -1
            args = r.arguments()
            reply = args[0] if args and isinstance(args[0], dict) else {}
            return int(reply.get("error", 0) or 0)
        except Exception:
            return -1


class Dictation(QObject):
    """One dictation at a time: start → listening → text → idle.

    phase: "off" (Speech Note not installed), "idle", "starting" (Speech Note
    starting, loading its model, getting the mic), "listening" (only once
    it's really hearing: the moment to talk), "finishing".
    """
    phase_changed = pyqtSignal(str)
    text = pyqtSignal(str)            # a dictated piece, to type into the message box
    failed = pyqtSignal(str)          # a short reason for the person

    def __init__(self, bus=None, parent=None):
        super().__init__(parent)
        self.bus = bus or SpeechNoteBus()
        self.phase = "idle" if self.bus.installed() else "off"
        self._note = ""                        # Speech Note's note as we last saw it
        self._got = 0                          # characters taken this time
        self._heard = False                    # Speech Note left idle at least once
        self._asked = False                    # start-listening sent, not hearing yet
        self._waited = 0
        self._timer = QTimer(self, interval=POLL_MS)
        self._timer.timeout.connect(self._tick)

    def refresh(self):
        """After Speech Note was installed or removed."""
        if not self.active:
            self._set("idle" if self.bus.installed() else "off")

    @property
    def available(self) -> bool:
        return self.phase != "off"

    @property
    def active(self) -> bool:
        return self.phase in ("starting", "listening", "finishing")

    def _set(self, phase: str):
        if phase != self.phase:
            self.phase = phase
            logger.info("Dictation: %s", phase)
            self.phase_changed.emit(phase)

    # ── controls ─────────────────────────────────────────────────────────────
    def toggle(self):
        if self.phase == "idle":
            self.start()
        elif self.phase == "starting":
            self.cancel()
        elif self.phase == "listening":
            self.stop()

    def start(self):
        if self.phase != "idle":
            return
        self._got = 0
        self._heard = False
        self._asked = False                    # start-listening sent, not hearing yet
        self._waited = 0
        if not self.bus.running():
            logger.info("Dictation: starting Speech Note")
            try:
                self.bus.launch()
            except Exception as e:
                logger.warning("Dictation: Speech Note didn't start (%s)", e)
                self._fail("Speech Note didn't start")
                return
        self._set("starting")
        self._timer.start()                    # first try after the start chime

    def stop(self):
        """Done talking: Speech Note finishes the text, then it's typed in."""
        if self.phase == "starting" and getattr(self, "_asked", False):
            self.cancel()
        elif self.phase == "listening":
            self.bus.invoke("stop-listening")
            self._waited = 0
            self._set("finishing")

    def cancel(self):
        """Throw away what's being dictated (a call started, the page closed)."""
        if not self.active:
            return
        if self.phase in ("listening", "finishing") or getattr(self, "_asked", False):
            self.bus.invoke("cancel")
        self._end()

    # ── progress ─────────────────────────────────────────────────────────────
    def _tick(self):
        self._waited += POLL_MS
        st = self.bus.state()
        if self.phase == "starting":
            if st == NOT_CONFIGURED:
                self._fail("Speech Note has no speech-to-text model yet: add one in Speech Note")
            elif self._asked:
                # Asked; "listening" (and the chime) only once it really hears.
                if st in LISTENING and self.bus.task_state() != TASK_INITIALIZING:
                    self._waited = 0
                    self._heard = True
                    self._set("listening")
                elif self._waited >= START_WAIT_S * 1000:
                    self.bus.invoke("cancel")
                    self._fail("Speech Note didn't start listening")
            elif st == IDLE:
                self._note = self.bus.note() or ""
                err = self.bus.invoke("start-listening")
                if err == 0:
                    self._asked = True
                elif err == ACTIONS_OFF:
                    self._fail(ACTIONS_OFF_HELP)
                else:
                    self._fail(f"Speech Note didn't start listening (error {err})")
            elif self._waited >= START_WAIT_S * 1000:
                self._fail("Speech Note isn't ready")
            return
        self._take_new_words()
        if self.phase == "listening":
            if st is not None and st != IDLE:
                self._heard = True
            elif st == IDLE and (self._heard or self._waited > 3000):
                self._waited = 0
                self._set("finishing")         # it stopped by itself (a pause)
            elif st is None:
                self._fail("Speech Note closed")
            if self._waited >= MAX_LISTEN_S * 1000:
                self.stop()
        elif self.phase == "finishing":
            if st == IDLE and (self._got or self._waited >= FINISH_WAIT_S * 1000):
                if not self._got:
                    logger.info("Dictation: nothing heard")
                self._end()
            elif self._waited >= (FINISH_WAIT_S + 60) * 1000:
                self._end()

    def _take_new_words(self):
        now = self.bus.note()
        if now is None or now == self._note:
            return
        part = new_part(self._note, now)
        self._note = now
        if part:
            self._got += len(part)
            logger.info("Dictation: %d characters", len(part))
            self.text.emit(part)

    def _end(self):
        self._timer.stop()
        self._asked = False
        self._set("idle")

    def _fail(self, why: str):
        logger.warning("Dictation: %s", why)
        self._end()
        self.failed.emit(why)
