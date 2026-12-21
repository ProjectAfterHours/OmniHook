"""
Setting up Speech Note for dictation, on request (Settings › Dictation, or
the first click on Dictate message).

  1. Install Speech Note from Flathub for this user (no password; adds the
     Flathub source for this user if it's missing).
  2. Start it once in the background so it writes its model catalog, then
     close it.
  3. Download its English (or your language's) FasterWhisper Small speech
     model into Speech Note's own model folder.
  4. Set Speech Note up for OmniHook: allow other apps to start dictation,
     no desktop banners (OmniHook shows its own status), never put dictated
     text in a banner, keep the note (OmniHook reads new words from it), and
     use that model.

Speech Note is closed while its settings are written (it would write its own
over them). Nothing here needs sudo.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Callable, Optional

from PyQt6.QtCore import QLocale, QObject, QSettings, QThread, pyqtSignal

from core.services import dictation

logger = logging.getLogger(__name__)

APP_ID = dictation.APP_ID
FLATHUB = "https://dl.flathub.org/repo/flathub.flatpakrepo"

UNAVAILABLE = "unavailable"        # no Flatpak and no Speech Note
NOT_INSTALLED = "not_installed"
NO_MODEL = "no_model"
NEEDS_SETUP = "needs_setup"        # installed, but other apps can't start dictation
READY = "ready"

_FLATPAK_DIR = Path.home() / ".var/app" / APP_ID
_NATIVE_CACHE = Path.home() / ".cache/net.mkiol/dsnote"

# Used when Speech Note's catalog can't be read (its model ids, same files).
_FALLBACK_MODEL = {
    "model_id": "en_fasterwhisper_small",
    "size": "257618046",
    "urls": [
        "https://huggingface.co/mukowaty/faster-whisper-int8/resolve/"
        "15d956df6a221df330485e243b2a5ed41f0e2728/faster-whisper-small-int8/" + f
        for f in ("model.bin", "config.json", "tokenizer.json", "vocabulary.json")
    ],
}


def _run(cmd, timeout=20, run=subprocess.run) -> tuple[int, str]:
    try:
        r = run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout or ""
    except Exception:
        return 1, ""


# ── where things are ─────────────────────────────────────────────────────────

def flatpak_installed() -> bool:
    return _run(["flatpak", "info", APP_ID])[0] == 0 if shutil.which("flatpak") else False


def native_installed() -> bool:
    return bool(shutil.which("dsnote"))


def settings_file() -> Path:
    for f in dictation.SETTINGS_FILES:
        if f.exists():
            return f
    return dictation.SETTINGS_FILES[0 if not native_installed() else 1]


def _settings() -> QSettings:
    """For reading only. Writing goes through ini_set, line by line, so
    Speech Note's own lines (its note, in its Qt's text format) are left as
    they are."""
    return QSettings(str(settings_file()), QSettings.Format.IniFormat)


def ini_set(path: Path, values: dict[tuple[str, str], str]) -> None:
    """Set (section, key) = value in an ini file, changing only those lines."""
    lines = path.read_text(encoding="utf-8", errors="surrogateescape").splitlines() \
        if path.exists() else []
    todo = dict(values)
    section = None
    out: list[str] = []

    def flush(sec):
        for (s_, k), v in list(todo.items()):
            if s_ == sec:
                out.append(f"{k}={v}")
                del todo[(s_, k)]

    for line in lines:
        m = re.match(r"^\[(.+)\]\s*$", line)
        if m:
            if section is not None:
                while out and not out[-1].strip():
                    out.pop()
                flush(section)
                out.append("")
            section = m.group(1)
            out.append(line)
            continue
        key = line.split("=", 1)[0].strip() if "=" in line else None
        if section is not None and key is not None and (section, key) in todo:
            out.append(f"{key}={todo.pop((section, key))}")
        else:
            out.append(line)
    if section is not None:
        while out and not out[-1].strip():
            out.pop()
        flush(section)
    for sec in sorted({s_ for s_, _ in todo}, key=lambda x: x != "General"):
        if out:
            out.append("")
        out.append(f"[{sec}]")
        flush(sec)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out) + "\n", encoding="utf-8", errors="surrogateescape")


def catalog_file() -> Path:
    if native_installed() and not flatpak_installed():
        return Path.home() / ".local/share/net.mkiol/dsnote/models.json"
    return _FLATPAK_DIR / "data/net.mkiol/dsnote/models.json"


def models_dir() -> Path:
    s = _settings()
    custom = str(s.value("service/models_dir", "") or s.value("lang_models_dir", "") or "")
    if custom:
        return Path(custom)
    if native_installed() and not flatpak_installed():
        return _NATIVE_CACHE / "speech-models"
    return _FLATPAK_DIR / "cache/net.mkiol/dsnote/speech-models"


def _truthy(v) -> bool:
    return str(v).lower() in ("true", "1")


def current_model() -> str:
    return str(_settings().value("service/default_model", "") or "")


def model_present(model_id: str) -> bool:
    if not model_id:
        return False
    p = models_dir() / model_id
    return p.is_file() or (p.is_dir() and any(p.iterdir()))


def status() -> str:
    if not (flatpak_installed() or native_installed()):
        return NOT_INSTALLED if shutil.which("flatpak") else UNAVAILABLE
    if not model_present(current_model()):
        return NO_MODEL
    if not _truthy(_settings().value("actions_api_enabled", False)):
        return NEEDS_SETUP
    return READY


def download_size() -> str:
    """Flathub's download size for Speech Note, e.g. "1.2 GB" ("" if unknown)."""
    rc, out = _run(["flatpak", "remote-info", "flathub", APP_ID], timeout=20)
    m = re.search(r"Download:\s*(.+)", out) if rc == 0 else None
    return m.group(1).strip() if m else ""


# ── the steps ────────────────────────────────────────────────────────────────

def pick_model(catalog: Optional[dict], lang: str = "") -> dict:
    """FasterWhisper Small for the language (English if there's none)."""
    lang = (lang or QLocale().name()[:2] or "en").lower()
    models = (catalog or {}).get("models", [])
    by_id = {m.get("model_id"): m for m in models if isinstance(m, dict)}
    for mid in (f"{lang}_fasterwhisper_small", "en_fasterwhisper_small"):
        m = by_id.get(mid)
        if m and m.get("urls"):
            return m
    return _FALLBACK_MODEL


def configure(model_id: str) -> None:
    """Speech Note's settings for OmniHook (Speech Note must be closed)."""
    values = {
        ("General", "actions_api_enabled"): "true",
        ("General", "desktop_notification_policy"): "0",      # Never: OmniHook shows its status
        ("General", "desktop_notification_details"): "false",  # never dictated text in a banner
        ("General", "keep_last_note"): "true",                 # the note is saved: OmniHook reads it
    }
    if model_id:
        enabled = _settings().value("service/enabled_models", []) or []
        if isinstance(enabled, str):
            enabled = [enabled]
        enabled = [e for e in enabled if e] + ([] if model_id in enabled else [model_id])
        values[("service", "default_model")] = model_id
        values[("service", "enabled_models")] = ", ".join(enabled)
    ini_set(settings_file(), values)
    logger.info("Speech Note: set up for dictation (model %s)", model_id)


def close_speech_note() -> None:
    if flatpak_installed():
        _run(["flatpak", "kill", APP_ID], timeout=10)
    else:
        _run(["pkill", "-x", "dsnote"], timeout=10)
    for _ in range(20):
        if not dictation.SpeechNoteBus().running():
            return
        time.sleep(0.25)


class SetupWorker(QThread):
    """Runs the whole set-up off the GUI thread."""
    progress = pyqtSignal(str, int)       # what's happening, percent (-1: unknown)
    done = pyqtSignal(bool, str)          # ok, message

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop = False

    def cancel(self):
        self._stop = True

    def run(self):
        try:
            self._setup()
            self.done.emit(True, "Speech Note is set up for dictation")
        except _Stopped:
            self.done.emit(False, "Set-up stopped")
        except Exception as e:
            logger.warning("Speech Note set-up failed: %s", e)
            self.done.emit(False, str(e) or "Set-up failed")

    def _setup(self):
        if not (flatpak_installed() or native_installed()):
            self._install()
        self.progress.emit("Getting Speech Note ready…", -1)
        catalog = self._first_run()
        model = pick_model(catalog)
        mid = model["model_id"]
        if not model_present(mid):
            self._download(model)
        self.progress.emit("Setting up Speech Note…", 99)
        close_speech_note()
        configure(mid)
        self.progress.emit("Done", 100)

    # 1. Flathub
    def _install(self):
        if not shutil.which("flatpak"):
            raise RuntimeError("Flatpak isn't installed (sudo apt install flatpak)")
        self.progress.emit("Adding Flathub…", -1)
        rc, _ = _run(["flatpak", "remote-add", "--user", "--if-not-exists", "flathub", FLATHUB],
                     timeout=60)
        if rc != 0:
            raise RuntimeError("Couldn't add Flathub")
        logger.info("Speech Note: installing from Flathub")
        # flatpak prints no percentages when it isn't writing to a terminal,
        # and its byte counters include unpacking, so: a moving bar and the
        # time so far.
        proc = subprocess.Popen(
            ["flatpak", "install", "--user", "-y", "--noninteractive", "flathub", APP_ID],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        t0 = time.monotonic()
        while proc.poll() is None:
            if self._stop:
                proc.terminate()
                raise _Stopped()
            secs = int(time.monotonic() - t0)
            self.progress.emit(f"Downloading and installing Speech Note… {secs // 60}:{secs % 60:02d}",
                               -1)
            time.sleep(1)
        if proc.wait() != 0:
            raise RuntimeError("Speech Note didn't install from Flathub")
        logger.info("Speech Note: installed")

    # 2. first run: its catalog
    def _first_run(self) -> Optional[dict]:
        cat = catalog_file()
        if not cat.exists():
            bus = dictation.SpeechNoteBus()
            if not bus.running():
                bus.launch()
            for _ in range(240):                       # up to a minute
                if cat.exists() or self._stop:
                    break
                time.sleep(0.25)
            if self._stop:
                raise _Stopped()
        try:
            return json.loads(cat.read_text())
        except Exception:
            return None

    # 3. the speech model
    def _download(self, model: dict):
        mid = model["model_id"]
        dest = models_dir() / mid
        tmp = dest.with_name(mid + ".omnihook-part")
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        total = int(model.get("size") or 0) or 1
        got = 0
        logger.info("Speech Note: downloading model %s", mid)
        for url in model["urls"]:
            name = url.rstrip("/").rsplit("/", 1)[-1]
            with urllib.request.urlopen(url, timeout=60) as r, open(tmp / name, "wb") as f:
                while True:
                    if self._stop:
                        shutil.rmtree(tmp, ignore_errors=True)
                        raise _Stopped()
                    block = r.read(1 << 16)
                    if not block:
                        break
                    f.write(block)
                    got += len(block)
                    self.progress.emit("Downloading the speech model…",
                                       70 + min(28, got * 28 // total))
        shutil.rmtree(dest, ignore_errors=True)
        tmp.rename(dest)
        logger.info("Speech Note: model ready")


class _Stopped(Exception):
    pass


def remove() -> bool:
    """Uninstall Speech Note (its downloaded models and settings stay)."""
    close_speech_note()
    rc, _ = _run(["flatpak", "uninstall", "-y", "--noninteractive", APP_ID], timeout=300)
    logger.info("Speech Note: %s", "removed" if rc == 0 else "not removed")
    return rc == 0


class SetupController(QObject):
    """One set-up at a time, shared by Settings and the Messages page."""
    progress = pyqtSignal(str, int)
    finished = pyqtSignal(bool, str)
    changed = pyqtSignal()             # status may have changed

    def __init__(self, parent=None):
        super().__init__(parent)
        self.worker: Optional[SetupWorker] = None
        self.last = ("", -1)

    @property
    def busy(self) -> bool:
        return self.worker is not None

    def start(self):
        if self.worker is not None:
            return
        self.worker = SetupWorker(self)
        self.worker.progress.connect(self._on_progress)
        self.worker.done.connect(self._on_done)
        self.worker.start()
        self.changed.emit()

    def cancel(self):
        if self.worker is not None:
            self.worker.cancel()

    def _on_progress(self, text: str, pct: int):
        self.last = (text, pct)
        self.progress.emit(text, pct)

    def _on_done(self, ok: bool, msg: str):
        w, self.worker = self.worker, None
        if w is not None:
            w.wait(2000)
            w.deleteLater()
        self.last = ("", -1)
        self.finished.emit(ok, msg)
        self.changed.emit()


_controller: Optional[SetupController] = None


def controller() -> SetupController:
    global _controller
    from PyQt6 import sip
    if _controller is None or sip.isdeleted(_controller):
        _controller = SetupController()
    return _controller
