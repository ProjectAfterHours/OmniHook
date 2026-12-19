"""GNOME launcher and autostart entries (freedesktop .desktop files)."""
from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path

from core.brand import APP_ID, APP_NAME, OLD_APP_ID   # APP_ID: launcher, icon, setDesktopFileName
ROOT = Path(__file__).resolve().parents[2]
# The .deb puts a marker next to main.py: then the system provides the
# launcher and icons (/usr/share), and `omnihook` is on PATH.
PACKAGED = (ROOT / "PACKAGED").exists()


def _xdg(var: str, default: str) -> Path:
    return Path(os.environ.get(var) or (Path.home() / default))


def applications_dir() -> Path:
    return _xdg("XDG_DATA_HOME", ".local/share") / "applications"


def autostart_dir() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "autostart"


def exec_command(extra: str = "") -> str:
    if PACKAGED:
        return f"omnihook {extra}".strip()
    cmd = f"{shlex.quote(sys.executable)} {shlex.quote(str(ROOT / 'main.py'))}"
    ui = os.environ.get("HANDSFREE_UI", "")
    if ui in ("classic", "next"):
        # keep the interface this instance was started with (--ui)
        extra = f"--ui {ui} {extra}"
    return f"{cmd} {extra}".strip()


def desktop_entry(autostart: bool = False) -> str:
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        f"Name={APP_NAME}",
        "GenericName=Phone Calls",
        "Comment=Make and take your phone's calls on this computer over Bluetooth",
        f"Exec={exec_command('--minimised' if autostart else '')}",
        f"Icon={APP_ID}",
        "Terminal=false",
        "Categories=Network;Telephony;",
        "Keywords=phone;call;bluetooth;handsfree;omnihook;dialer;contacts;",
        "StartupNotify=true",
        f"StartupWMClass={APP_ID}",
        "SingleMainWindow=true",
    ]
    if autostart:
        lines += ["X-GNOME-Autostart-enabled=true", "NoDisplay=true"]
    return "\n".join(lines) + "\n"


def autostart_path() -> Path:
    return autostart_dir() / f"{APP_ID}.desktop"


def autostart_enabled() -> bool:
    p = autostart_path()
    if not p.exists():
        return False
    text = p.read_text(errors="ignore")
    return "Hidden=true" not in text and "X-GNOME-Autostart-enabled=false" not in text


def set_autostart(enabled: bool) -> None:
    p = autostart_path()
    if enabled:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(desktop_entry(autostart=True))
    elif p.exists():
        p.unlink()


def launcher_path() -> Path:
    return applications_dir() / f"{APP_ID}.desktop"


def install_launcher() -> Path:
    """Write the app launcher and hicolor icons for the current user."""
    p = launcher_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(desktop_entry())
    icons = _xdg("XDG_DATA_HOME", ".local/share") / "icons" / "hicolor"
    for size in (16, 32, 48, 64, 128, 256, 512):
        src = ROOT / "resources" / f"icon_{size}.png"
        if src.exists():
            d = icons / f"{size}x{size}" / "apps"
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{APP_ID}.png").write_bytes(src.read_bytes())
    svg = ROOT / "resources" / "icon.svg"
    if svg.exists():
        d = icons / "scalable" / "apps"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{APP_ID}.svg").write_bytes(svg.read_bytes())
    _refresh_icon_index(icons)
    return p


def _refresh_icon_index(icons: Path) -> None:
    """A hicolor folder with an icon-theme.cache hides icons added after it
    was built (GNOME then shows a generic icon): rebuild it if there is one."""
    if not (icons / "icon-theme.cache").exists():
        return
    import subprocess
    try:
        subprocess.run(["gtk-update-icon-cache", "-f", "-t", str(icons)],
                       capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        pass


def migrate_launcher() -> bool:
    """After the rename: replace a OmniHook launcher/autostart entry and its
    icons with OmniHook's. Only touches what an earlier version installed."""
    apps, auto = applications_dir(), autostart_dir()
    old_launcher, old_auto = apps / f"{OLD_APP_ID}.desktop", auto / f"{OLD_APP_ID}.desktop"
    changed = False
    if old_launcher.exists():
        if not PACKAGED:                 # installed copies use the system launcher
            install_launcher()
        old_launcher.unlink()
        icons = _xdg("XDG_DATA_HOME", ".local/share") / "icons" / "hicolor"
        for f in list(icons.glob(f"*/apps/{OLD_APP_ID}.png")) + list(icons.glob(f"*/apps/{OLD_APP_ID}.svg")):
            f.unlink()
        changed = True
    if old_auto.exists():
        set_autostart(True)
        old_auto.unlink()
        changed = True
    return changed
