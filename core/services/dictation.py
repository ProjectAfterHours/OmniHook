"""
Dictation for Messages, through Speech Note (net.mkiol.SpeechNote).

Speech Note does the listening and the speech-to-text, offline, on this
computer. OmniHook asks it over D-Bus to "start-listening-clipboard": Speech
Note puts what was said on the clipboard, OmniHook picks it up from there and
puts back whatever was on the clipboard before. Nothing is sent anywhere, and
no dictated text is written to the log (only its length).

Speech Note is optional: without it the Messages mic button stays hidden.
"""
from __future__ import annotations

import logging
import shutil
import subprocess
from typing import Callable, Optional

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

logger = logging.getLogger(__name__)

APP_ID = "net.mkiol.SpeechNote"
_PATH = "/net/mkiol/SpeechNote"

# Speech Note's State property: 3 is idle; 4, 5 and 7 are its listening modes.
IDLE = 3
NOT_CONFIGURED = 1

START_WAIT_S = 30          # for Speech Note to start and load its speech model
FINISH_WAIT_S = 4          # after it goes idle, for the text to reach the clipboard
MAX_LISTEN_S = 120         # stops by itself after this
POLL_MS = 300

# Speech Note's answer when "Allow external applications to invoke actions"
# is off in its Settings (it is off until turned on).
ACTIONS_OFF = 10
ACTIONS_OFF_HELP = ("Speech Note isn't allowing other apps to start dictation. In Speech Note, "
                    "open Settings and turn on “Allow external applications to invoke actions”.")


def new_part(before: str, now: str) -> str:
    """The newly dictated part of the clipboard text: Speech Note may put each
    sentence there alone, or everything so far."""
    now = (now or "").strip()
    if not now or now == (before or "").strip():
        return ""
    before = (before or "").strip()
    if before and now.startswith(before):
        return now[len(before):].strip()
    return now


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

    def state(self) -> Optional[int]:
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

    phase: "off" (Speech Note not installed), "idle", "starting", "listening",
    "finishing".
    """
    phase_changed = pyqtSignal(str)
    text = pyqtSignal(str)            # a dictated piece, to type into the message box
    failed = pyqtSignal(str)          # a short reason for the person

    def __init__(self, clipboard=None, bus=None, parent=None):
        super().__init__(parent)
        self.bus = bus or SpeechNoteBus()
        self.clip = clipboard
        self.phase = "idle" if self.bus.installed() else "off"
        self._saved: Optional[str] = None      # the clipboard before dictation
        self._last = ""                        # the clipboard as we last saw it
        self._mine = ""                        # the last dictated text we took
        self._heard = False                    # Speech Note left idle at least once
        self._waited = 0
        self._timer = QTimer(self, interval=POLL_MS)
        self._timer.timeout.connect(self._tick)
        if self.clip is not None:
            self.clip.dataChanged.connect(self._on_clipboard)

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
        elif self.phase in ("starting",):
            self.cancel()
        elif self.phase == "listening":
            self.stop()

    def start(self):
        if self.phase != "idle":
            return
        self._saved = self._clip_text()
        self._last = self._saved or ""
        self._mine = ""
        self._heard = False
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
        if self.phase == "listening":
            self.bus.invoke("stop-listening")
            self._waited = 0
            self._set("finishing")

    def cancel(self):
        """Throw away what's being dictated (a call started, the page closed)."""
        if not self.active:
            return
        if self.phase in ("listening", "finishing"):
            self.bus.invoke("cancel")
        self._end(restore=True)

    # ── progress ─────────────────────────────────────────────────────────────
    def _tick(self):
        self._waited += POLL_MS
        st = self.bus.state()
        if self.phase == "starting":
            if st == NOT_CONFIGURED:
                self._fail("Speech Note has no speech-to-text model yet: add one in Speech Note")
            elif st == IDLE:
                err = self.bus.invoke("start-listening-clipboard")
                if err == 0:
                    self._waited = 0
                    self._set("listening")
                elif err == ACTIONS_OFF:
                    self._fail(ACTIONS_OFF_HELP)
                else:
                    self._fail(f"Speech Note didn't start listening (error {err})")
            elif self._waited >= START_WAIT_S * 1000:
                self._fail("Speech Note isn't ready")
        elif self.phase == "listening":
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
            if st == IDLE and self._waited >= FINISH_WAIT_S * 1000:
                if not self._mine:
                    logger.info("Dictation: nothing heard")
                self._end(restore=True)
            elif self._waited >= (FINISH_WAIT_S + 60) * 1000:
                self._end(restore=True)

    def _on_clipboard(self):
        if self.phase not in ("listening", "finishing"):
            return
        now = self._clip_text() or ""
        part = new_part(self._last, now)
        self._last = now
        if part:
            self._mine = now
            logger.info("Dictation: %d characters", len(part))
            self.text.emit(part)

    def _end(self, restore: bool):
        self._timer.stop()
        saved, mine = self._saved, self._mine
        self._saved, self._mine = None, ""
        self._set("idle")                      # first, so putting it back isn't "dictated"
        if restore and mine and self.clip is not None:
            # Put back what was copied before, unless something else was
            # copied in the meantime.
            if (self._clip_text() or "") == mine:
                self.clip.setText(saved or "")

    def _fail(self, why: str):
        logger.warning("Dictation: %s", why)
        self._end(restore=True)
        self.failed.emit(why)

    def _clip_text(self) -> Optional[str]:
        try:
            return self.clip.text() if self.clip is not None else None
        except Exception:
            return None
