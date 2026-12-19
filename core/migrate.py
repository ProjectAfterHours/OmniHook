"""One-time move of a user's HandsFree folders to OmniHook's.

Runs at start-up, before logging opens its file. Each folder moves only if
the old one exists and the new one doesn't, so it runs once and never
overwrites anything. Skipped while an older copy of the app is running (it
still has those folders open).
"""
from __future__ import annotations

import os
from pathlib import Path

from core.brand import APP_ID, APP_NAME, OLD_APP_ID, OLD_APP_NAME


def _xdg(var: str, default: str) -> Path:
    return Path(os.environ.get(var) or (Path.home() / default))


def folder_moves() -> list[tuple[Path, Path]]:
    config = _xdg("XDG_CONFIG_HOME", ".config")
    data = _xdg("XDG_DATA_HOME", ".local/share")
    cache = _xdg("XDG_CACHE_HOME", ".cache")
    return [
        (config / OLD_APP_ID, config / APP_ID),         # settings, contacts, Messages sign-in, log
        (data / OLD_APP_ID, data / APP_ID),             # voice models
        (cache / OLD_APP_ID, cache / APP_ID),
        (config / OLD_APP_NAME, config / APP_NAME),     # window sizes (Qt settings)
    ]


def other_copy_running(root: Path, me: int | None = None) -> bool:
    """Another process running this app's main.py (an older, unrenamed copy)."""
    me = me or os.getpid()
    main = str(root / "main.py")
    try:
        import psutil
    except ImportError:
        return False
    for p in psutil.process_iter(["pid", "cmdline", "cwd"]):
        try:
            if p.info["pid"] == me:
                continue
            cmd = p.info["cmdline"] or []
            if any(a in (main, "/usr/bin/omnihook")
                   or (a == "main.py" and p.info["cwd"] == str(root)) for a in cmd):
                return True
        except (psutil.Error, TypeError):
            continue
    return False


def migrate(root: Path) -> list[str]:
    """Move the old folders; returns a line per move, for the log."""
    done = []
    if other_copy_running(root):
        return ["skipped: an older copy of the app is still running"]
    for old, new in folder_moves():
        if old.is_dir() and not old.is_symlink() and not new.exists():
            try:
                os.rename(old, new)
                done.append(f"{old} → {new}")
            except OSError as e:
                done.append(f"could not move {old}: {e}")
    cfg = _xdg("XDG_CONFIG_HOME", ".config")
    # Files inside that carry the old name.
    for old, new in ((cfg / APP_ID / f"{OLD_APP_ID}.log", cfg / APP_ID / f"{APP_ID}.log"),
                     (cfg / APP_NAME / f"{OLD_APP_NAME}.conf", cfg / APP_NAME / f"{APP_NAME}.conf")):
        if old.exists() and not new.exists():
            os.rename(old, new)
    for rotated in sorted((cfg / APP_ID).glob(f"{OLD_APP_ID}.log.*")):
        target = rotated.with_name(rotated.name.replace(OLD_APP_ID, APP_ID, 1))
        if not target.exists():
            os.rename(rotated, target)
    return done
