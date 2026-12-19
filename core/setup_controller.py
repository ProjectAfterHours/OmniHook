"""Runs the set-up check and its fixes; publishes the result as AppState.setup.

The checks themselves are in core/services/setup_check.py. This class only
gathers facts off the UI thread (D-Bus calls can block), re-checks when
anything relevant changes, and carries out the actions the Set up page
offers.
"""
from __future__ import annotations

import logging
import subprocess
import threading
from typing import Callable, Optional

from PyQt6.QtCore import QObject, QTimer, pyqtSignal, pyqtSlot

from core.services import setup_check as sc

logger = logging.getLogger(__name__)

RETRY_AFTER_FIX_MS = (1500, 4000, 8000)


class SetupController(QObject):
    _facts_ready = pyqtSignal(object)
    _fix_done = pyqtSignal(bool, str)
    _studio_done = pyqtSignal(bool, str)

    def __init__(self, state, hfp: Callable[[], object], power_on: Callable[[], None],
                 on_ready: Optional[Callable[[], None]] = None,
                 open_bluetooth: Optional[Callable[[], None]] = None,
                 fixer: Callable = sc.apply_calls_fix, roles: Callable = sc.roles_claim_hf,
                 studio: Callable = lambda: (sc.studio_display_present(), sc.studio_fix_present()),
                 studio_fixer: Callable = sc.apply_studio_fix,
                 voice: Callable[[], object] = lambda: None,
                 parent=None):
        super().__init__(parent)
        self._state = state
        self._hfp = hfp
        self._power_on = power_on
        self._on_ready = on_ready
        self._open_bluetooth = open_bluetooth or _open_gnome_bluetooth
        self._fixer = fixer
        self._roles = roles
        self._studio = studio
        self._studio_fixer = studio_fixer
        self._voice = voice                  # -> IntelligenceEngine or None
        self._voice_bound = None
        self._voice_progress = (0, 0)
        self._last_facts: dict = {}
        self._registration = sc.REG_PENDING
        self._registration_detail = ""
        self._fix_tried = False
        self._busy = ""
        self._message = ""
        self._fix_msg = ""
        self._was_ready = False
        self._facts_ready.connect(self._apply)
        self._fix_done.connect(self._after_fix)
        self._studio_done.connect(self._after_studio)
        self._debounce = QTimer(self, singleShot=True, interval=400)
        self._debounce.timeout.connect(self.recheck)
        state.changed.connect(self._on_state)

    # ── Inputs ───────────────────────────────────────────────────────────────
    @pyqtSlot(str, str)
    def on_registration(self, status: str, detail: str = ""):
        self._registration, self._registration_detail = status, detail
        if status == sc.REG_OK and self._busy:
            self._busy, self._message = "", self._fix_msg
        self.recheck()

    def _on_state(self, name: str):
        if name in ("devices", "connection"):
            self._debounce.start()

    def recheck(self):
        hfp = self._hfp()
        if hfp is None:
            return

        def work():
            try:
                facts = hfp.bluez_facts()
            except Exception:
                logger.exception("Set-up check failed")
                facts = {"bluez": True, "adapters": [{"powered": True}], "phones": []}
            try:
                facts["roles_claim_hf"] = self._roles()
            except Exception:
                facts["roles_claim_hf"] = None
            try:
                facts["studio_display"], facts["studio_fixed"] = self._studio()
            except Exception:
                facts["studio_display"], facts["studio_fixed"] = False, False
            self._facts_ready.emit(facts)
        threading.Thread(target=work, daemon=True, name="SetupCheck").start()

    # ── Result ───────────────────────────────────────────────────────────────
    def _bind_voice(self, eng):
        if eng is None or eng is self._voice_bound:
            return
        self._voice_bound = eng
        eng.status_changed.connect(self._reapply)
        eng.install_progress.connect(self._on_voice_progress)
        eng.install_finished.connect(self._on_voice_finished)

    def _voice_facts(self) -> dict:
        eng = self._voice()
        self._bind_voice(eng)
        if eng is None:
            return {"voice": None}
        mb = getattr(eng.spec, "approx_mb", 40)
        if eng.installing:
            return {"voice": "installing", "voice_mb": mb, "voice_progress": self._voice_progress}
        if not eng.cfg.intelligence.voice_dial:
            return {"voice": None}
        st = eng.status()
        if st.ready:
            return {"voice": "ready", "voice_mb": mb}
        return {"voice": "no_engine" if not st.engine else "missing", "voice_mb": mb}

    def _on_voice_progress(self, done: int, total: int):
        self._voice_progress = (done, total)
        self._reapply()

    def _on_voice_finished(self, ok: bool, msg: str):
        self._voice_progress = (0, 0)
        self._message = ("Voice dialing is ready: press Ctrl+Shift+V or the microphone button."
                         if ok else msg)
        self._reapply()

    def _reapply(self):
        if self._last_facts:
            self._apply(self._last_facts)

    @pyqtSlot(object)
    def _apply(self, d: dict):
        self._last_facts = d
        d = {**d, **self._voice_facts()}
        facts = sc.Facts(bluez=d.get("bluez", False), adapters=d.get("adapters", []),
                         phones=d.get("phones", []), registration=self._registration,
                         registration_detail=self._registration_detail,
                         roles_claim_hf=d.get("roles_claim_hf"), fix_tried=self._fix_tried,
                         studio_display=d.get("studio_display", False),
                         studio_fixed=d.get("studio_fixed", False),
                         voice=d.get("voice"), voice_mb=d.get("voice_mb", 40),
                         voice_progress=d.get("voice_progress", (0, 0)))
        report = sc.SetupReport(checks=sc.evaluate(facts), checked=True,
                                busy=self._busy, message=self._message)
        if report.problems:
            logger.info("Set-up check: %s", "; ".join(c.title for c in report.problems))
        elif not self._was_ready:
            logger.info("Set-up check: everything's ready")
        if report.ready and not self._was_ready and self._fix_tried and self._on_ready:
            self._on_ready()
        self._was_ready = report.ready
        self._state.set("setup", report)

    def _publish(self):
        cur = self._state.setup
        self._state.set("setup", sc.SetupReport(cur.checks, cur.checked, self._busy, self._message))

    # ── Actions from the Set up page ─────────────────────────────────────────
    def action(self, key: str):
        logger.info("Set-up action: %s", key)
        if key in ("fix_calls", "fix_studio_display") and self._state.in_call:
            self._message = "Not during a call: this restarts audio. Try again after the call."
            self._publish()
            return
        if key == "fix_calls":
            self._fix_calls()
        elif key == "fix_studio_display":
            self._fix_studio()
        elif key in ("install_voice", "cancel_voice"):
            eng = self._voice()
            if eng is not None:
                self._bind_voice(eng)
                self._message = ""
                (eng.install if key == "install_voice" else eng.cancel_install)()
                self._reapply()
        elif key == "power_on":
            self._power_on()
        elif key == "open_bluetooth":
            self._open_bluetooth()
        else:
            self._message = ""
            self.recheck()

    def _fix_calls(self):
        if self._busy:
            return
        self._busy = "Fixing: restarting audio…"
        self._message = ""
        self._publish()

        def work():
            try:
                ok, msg = self._fixer()
            except Exception as e:
                logger.exception("Set-up fix failed")
                ok, msg = False, f"The fix failed: {e}"
            self._fix_done.emit(ok, msg)
        threading.Thread(target=work, daemon=True, name="SetupFix").start()

    def _fix_studio(self):
        if self._busy:
            return
        self._busy = "Applying: restarting audio…"
        self._message = ""
        self._publish()

        def work():
            try:
                ok, msg = self._studio_fixer()
            except Exception as e:
                logger.exception("Studio Display fix failed")
                ok, msg = False, f"The fix failed: {e}"
            self._studio_done.emit(ok, msg)
        threading.Thread(target=work, daemon=True, name="SetupFix").start()

    @pyqtSlot(bool, str)
    def _after_studio(self, ok: bool, msg: str):
        self._busy, self._message = "", msg
        self._publish()
        self.recheck()

    @pyqtSlot(bool, str)
    def _after_fix(self, ok: bool, msg: str):
        self._fix_tried = True
        if not ok:
            self._busy, self._message = "", msg
            self._publish()
            self.recheck()
            return
        self._fix_msg = msg
        self._busy = "Fixing: taking the phone-call role…"
        self._publish()
        # WirePlumber lets go of the role as it restarts; try a few times.
        for i, delay in enumerate(RETRY_AFTER_FIX_MS):
            QTimer.singleShot(delay, lambda last=(i == len(RETRY_AFTER_FIX_MS) - 1):
                              self._retry(last))

    def _retry(self, last: bool):
        hfp = self._hfp()
        if self._registration == sc.REG_OK:
            return
        if hfp is not None:
            hfp.reregister()
        if last:
            QTimer.singleShot(1500, self._finish_retries)

    def _finish_retries(self):
        if self._busy:
            self._busy = ""
            if self._registration != sc.REG_OK:
                self._message = ""
            self.recheck()


def _open_gnome_bluetooth():
    for cmd in (["gnome-control-center", "bluetooth"], ["xdg-open", "settings://bluetooth"]):
        try:
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
            return
        except OSError:
            continue
    logger.warning("Couldn't open Bluetooth settings")
