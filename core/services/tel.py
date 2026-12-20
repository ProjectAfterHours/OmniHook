"""Phone links (tel: and callto:) clicked in a browser or another app.

The desktop entry declares OmniHook as a handler for x-scheme-handler/tel,
so xdg-open (GNOME, Firefox, Chrome, Brave…) starts `omnihook tel:…`. The
number goes into the Dialer, ready to call; nothing is dialled until you
press Call.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from urllib.parse import unquote

SCHEMES = ("tel", "callto")
MIME = "x-scheme-handler/tel"
DESKTOP = "omnihook.desktop"


def is_link(arg: str) -> bool:
    return bool(arg) and arg.split(":", 1)[0].lower() in SCHEMES and ":" in arg


def number_from(arg: str) -> str:
    """'tel:+1-330-555-0100;ext=12' → '+13305550100'. '' if there's no number.

    Keeps a leading +, digits, and * and # (for service codes). Parameters
    after ';' and the '//' some callto: links have are dropped.
    """
    if not is_link(arg):
        return ""
    body = unquote(arg.split(":", 1)[1]).strip().lstrip("/")
    body = body.split(";", 1)[0].split("?", 1)[0]
    plus = body.lstrip().startswith("+")
    digits = re.sub(r"[^0-9*#]", "", body)
    if not re.search(r"\d", digits):
        return ""
    return ("+" if plus else "") + digits[:32]


# ── default handler (Settings › Calling › Phone links) ────────────────────────
def default_handler(run=subprocess.run) -> str:
    """The desktop file that opens tel: links now ('' if none or unknown)."""
    if not shutil.which("xdg-mime"):
        return ""
    try:
        r = run(["xdg-mime", "query", "default", MIME], capture_output=True, text=True, timeout=5)
        return (r.stdout or "").strip()
    except Exception:
        return ""


def is_default(run=subprocess.run) -> bool:
    return default_handler(run) == DESKTOP


def make_default(run=subprocess.run) -> bool:
    """Make OmniHook open tel: links (writes ~/.config/mimeapps.list)."""
    if not shutil.which("xdg-mime"):
        return False
    try:
        run(["xdg-mime", "default", DESKTOP, MIME], capture_output=True, timeout=5)
    except Exception:
        return False
    return is_default(run)
