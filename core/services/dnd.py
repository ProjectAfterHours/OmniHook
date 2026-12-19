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

logger = logging.getLogger(__name__)

_SCHEMA = "org.gnome.desktop.notifications"
_KEY = "show-banners"


def do_not_disturb() -> bool:
    """True when GNOME's Do Not Disturb is on."""
    exe = shutil.which("gsettings")
    if not exe:
        return False
    try:
        r = subprocess.run([exe, "get", _SCHEMA, _KEY], capture_output=True, text=True, timeout=1.5)
    except (OSError, subprocess.SubprocessError) as e:
        logger.debug("Couldn't read Do Not Disturb: %s", e)
        return False
    return r.returncode == 0 and r.stdout.strip() == "false"
