"""Click to dial in any app: OmniHook's small GNOME Shell extension.

Highlight a phone number anywhere and press Super+Shift+P: the extension
(resources/gnome-extension/) reads the highlighted text, which on Wayland
only GNOME Shell can do, and opens it as a tel: link, so it lands in
OmniHook's Dialer. Settings › Calling installs and removes it here, in the
user's own extensions folder; no store or signing is involved.

GNOME on Wayland loads a newly installed extension only at the next login,
so after installing, the status is NEEDS_LOGIN until the user logs out and
back in.
"""
from __future__ import annotations

import ast
import os
import shutil
import subprocess
from pathlib import Path

UUID = "omnihook-dial@projectafterhours.github.io"
SHORTCUT = "Super+Shift+P"
SOURCE = Path(__file__).resolve().parents[2] / "resources" / "gnome-extension" / UUID

UNAVAILABLE = "unavailable"    # not GNOME, or the tools are missing
BLOCKED = "blocked"            # extensions are switched off in GNOME's Extensions app
OFF = "off"                    # not installed
DISABLED = "disabled"          # installed, but switched off in GNOME's Extensions app
NEEDS_LOGIN = "needs_login"    # installed and turned on; GNOME loads it at the next login
ON = "on"


def _home_ext() -> Path:
    data = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(data) / "gnome-shell" / "extensions" / UUID


def _run(cmd: list, run=subprocess.run):
    try:
        r = run(cmd, capture_output=True, text=True, timeout=5)
        return r.returncode, (r.stdout or "")
    except Exception:
        return 1, ""


def _list(run, key: str) -> list:
    rc, out = _run(["gsettings", "get", "org.gnome.shell", key], run)
    text = out.strip()
    if rc != 0 or not text:
        return []
    if text.startswith("@as"):
        text = text[3:].strip()
    try:
        value = ast.literal_eval(text)
        return [str(v) for v in value] if isinstance(value, list) else []
    except (ValueError, SyntaxError):
        return []


def _set_list(run, key: str, items: list) -> None:
    _run(["gsettings", "set", "org.gnome.shell", key, str(list(items))], run)


def available(environ=None) -> bool:
    env = environ if environ is not None else os.environ
    gnome = "gnome" in env.get("XDG_CURRENT_DESKTOP", "").lower()
    return gnome and SOURCE.is_dir() and bool(shutil.which("gsettings")) \
        and bool(shutil.which("gnome-extensions"))


def status(run=subprocess.run, environ=None) -> str:
    if not available(environ):
        return UNAVAILABLE
    if not _home_ext().is_dir():
        return OFF
    rc, out = _run(["gsettings", "get", "org.gnome.shell", "disable-user-extensions"], run)
    if out.strip() == "true":
        return BLOCKED
    if UUID not in _list(run, "enabled-extensions"):
        return DISABLED
    rc, out = _run(["gnome-extensions", "info", UUID], run)
    if rc != 0:
        return NEEDS_LOGIN                 # GNOME hasn't loaded it yet
    state = next((l.split(":", 1)[1].strip().upper() for l in out.splitlines()
                  if l.strip().lower().startswith("state:")), "")
    return ON if state in ("ACTIVE", "ENABLED") else NEEDS_LOGIN


def _copy() -> None:
    dest = _home_ext()
    if dest.exists():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(SOURCE, dest)


def install(run=subprocess.run, environ=None) -> str:
    """Copy the extension into the user's extensions folder and turn it on."""
    if not available(environ):
        return UNAVAILABLE
    _copy()
    return enable(run, environ)


def enable(run=subprocess.run, environ=None) -> str:
    """Turn the installed extension on (as the switch in GNOME Extensions does)."""
    if not available(environ):
        return UNAVAILABLE
    enabled = _list(run, "enabled-extensions")
    if UUID not in enabled:
        _set_list(run, "enabled-extensions", enabled + [UUID])
    disabled = _list(run, "disabled-extensions")
    if UUID in disabled:
        _set_list(run, "disabled-extensions", [u for u in disabled if u != UUID])
    _run(["gnome-extensions", "enable", UUID], run)   # takes effect now if GNOME knows it
    return status(run, environ)


def remove(run=subprocess.run, environ=None) -> str:
    _run(["gnome-extensions", "disable", UUID], run)
    enabled = _list(run, "enabled-extensions")
    if UUID in enabled:
        _set_list(run, "enabled-extensions", [u for u in enabled if u != UUID])
    dest = _home_ext()
    if dest.exists():
        shutil.rmtree(dest)
    return status(run, environ)


def refresh_if_installed() -> bool:
    """After an OmniHook update: give an installed extension the new files.
    GNOME picks them up at the next login. True if anything was copied."""
    dest = _home_ext()
    if not dest.is_dir() or not SOURCE.is_dir():
        return False
    try:
        same = all((dest / p.relative_to(SOURCE)).is_file()
                   and (dest / p.relative_to(SOURCE)).read_bytes() == p.read_bytes()
                   for p in SOURCE.rglob("*") if p.is_file())
        if not same:
            _copy()
        return not same
    except OSError:
        return False


# GNOME's own Extensions app first, then Extension Manager if that's what's installed.
EXTENSIONS_APPS = ("org.gnome.Extensions.desktop", "org.gnome.Shell.Extensions.desktop",
                   "com.mattjakeman.ExtensionManager.desktop")


def extensions_app() -> str:
    """The desktop file of an installed extensions app, or ''."""
    from PyQt6.QtCore import QStandardPaths
    for app in EXTENSIONS_APPS:
        path = QStandardPaths.locate(QStandardPaths.StandardLocation.ApplicationsLocation, app)
        if path and _runnable(path):
            return app
    return ""


def _runnable(desktop_file: str) -> bool:
    """False for placeholder launchers, like Ubuntu's org.gnome.Shell.Extensions
    (Exec=false) left behind when the real Extensions app isn't installed."""
    try:
        text = Path(desktop_file).read_text(errors="ignore")
    except OSError:
        return False
    execs = [l.split("=", 1)[1].strip() for l in text.splitlines() if l.startswith("Exec=")]
    return bool(execs) and execs[0].split()[0] not in ("false", "/bin/false", "/usr/bin/false")


def open_extensions() -> bool:
    app = extensions_app()
    if not app or not shutil.which("gtk-launch"):
        return False
    from PyQt6.QtCore import QProcess
    return QProcess.startDetached("gtk-launch", [app.removesuffix(".desktop")])[0]
