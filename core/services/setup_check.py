"""Set-up check: what OmniHook needs on this computer to take calls, and fixes.

Pure logic plus two small system helpers (no Qt). The controller gathers the
facts (BlueZ over D-Bus, the result of registering our hands-free profile),
`evaluate()` turns them into a SetupReport the interface shows, and
`apply_calls_fix()` performs the one fix OmniHook can make by itself:

On a stock Ubuntu, WirePlumber (the audio service) claims Bluetooth's
hands-free role (hfp_hf) for itself, so BlueZ refuses OmniHook's profile with
AlreadyExists and the phone never connects. The fix is a WirePlumber setting
in the user's own folder that leaves that one role to OmniHook, then a
restart of WirePlumber. No administrator rights; undone by deleting the file.
"""
from __future__ import annotations

import logging
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger(__name__)

# Registration outcomes reported by bluetooth.hfp_profile.
REG_PENDING = "pending"
REG_OK = "ok"
REG_CONFLICT = "conflict"        # BlueZ: another program has the HFP HF role
REG_NO_BLUEZ = "no_bluez"        # bluetoothd isn't running
REG_ERROR = "error"


# PipeWire's default (bluez5.roles) minus hfp_hf: nothing else changes.
ROLES_WITHOUT_HF = "[ a2dp_sink a2dp_source bap_sink bap_source hfp_ag ]"
FIX_NAME = "99-omnihook.conf"
FIX_TEXT = f"""\
# Written by OmniHook (Settings › Set up › Fix it).
# Leaves Bluetooth's phone-call role (hfp_hf) to OmniHook so your phone can
# connect to it for calls; every other Bluetooth audio role is unchanged.
# Delete this file and restart WirePlumber (systemctl --user restart
# wireplumber) to undo.
monitor.bluez.properties = {{
  bluez5.roles = {ROLES_WITHOUT_HF}
}}
"""
FIX_TEXT_LUA = f"""\
-- Written by OmniHook (Settings › Set up › Fix it): leaves Bluetooth's
-- phone-call role (hfp_hf) to OmniHook. Delete this file to undo.
bluez_monitor.properties["bluez5.roles"] = "{ROLES_WITHOUT_HF}"
"""

OK, PROBLEM, INFO = "ok", "problem", "info"


@dataclass(frozen=True)
class Check:
    key: str
    status: str                  # ok | problem | info
    title: str
    detail: str = ""
    action: str = ""             # fix_calls | power_on | open_bluetooth | ""
    action_label: str = ""


@dataclass(frozen=True)
class SetupReport:
    checks: tuple = ()
    checked: bool = False        # False until the first check has run
    busy: str = ""               # what a fix in progress is doing
    message: str = ""            # result of the last fix, shown once

    @property
    def problems(self) -> tuple:
        return tuple(c for c in self.checks if c.status == PROBLEM)

    @property
    def ready(self) -> bool:
        return self.checked and not self.problems


@dataclass
class Facts:
    bluez: bool = True                      # org.bluez is on the system bus
    adapters: list = field(default_factory=list)   # [{"path", "powered"}]
    phones: list = field(default_factory=list)     # paired phones offering calls
    registration: str = REG_PENDING
    registration_detail: str = ""
    roles_claim_hf: Optional[bool] = None   # WirePlumber config gives hfp_hf away?
    fix_tried: bool = False                 # Fix it already ran this session


def evaluate(f: Facts) -> tuple:
    """Facts → the checks shown to the user, in the order to fix them."""
    out = []
    if not f.bluez:
        out.append(Check(
            "bluetooth_service", PROBLEM, "Bluetooth service isn't running",
            "OmniHook talks to your phone through BlueZ, Linux's Bluetooth "
            "service. Start it with: sudo systemctl enable --now bluetooth"))
        return tuple(out)
    if not f.adapters:
        out.append(Check(
            "adapter", PROBLEM, "No Bluetooth adapter found",
            "This computer has no Bluetooth, or it's switched off in the "
            "firmware or with a key. A USB Bluetooth adapter works too."))
        return tuple(out)
    if not any(a.get("powered") for a in f.adapters):
        out.append(Check("power", PROBLEM, "Bluetooth is off",
                         "Turn it on so your phone can connect.",
                         "power_on", "Turn on"))
    else:
        out.append(Check("power", OK, "Bluetooth is on"))

    if f.registration == REG_OK:
        out.append(Check("calls_role", OK, "Ready for phone calls",
                         "OmniHook has Bluetooth's phone-call (hands-free) role."))
    elif f.registration == REG_CONFLICT:
        if f.fix_tried and f.roles_claim_hf is False:
            out.append(Check(
                "calls_role", PROBLEM, "Another program has the phone-call role",
                "Bluetooth's hands-free role is taken by another program, such "
                "as another hands-free app (an older HandsFree, for example). "
                "Quit it, then check again.", "recheck", "Check again"))
        else:
            out.append(Check(
                "calls_role", PROBLEM, "Ubuntu's audio service has the phone-call role",
                "WirePlumber claims Bluetooth's hands-free role, so your phone "
                "can't connect to OmniHook for calls. Fix it adds a setting to "
                "your own WirePlumber folder that leaves that role to OmniHook, "
                "then restarts audio (sound stops for a second). No password "
                "needed; delete the file to undo.",
                "fix_calls", "Fix it"))
    elif f.registration == REG_PENDING:
        out.append(Check("calls_role", INFO, "Checking the phone-call role…"))
    else:
        out.append(Check("calls_role", PROBLEM, "Couldn't take the phone-call role",
                         f.registration_detail or "See Diagnostics for the log.",
                         "recheck", "Check again"))

    if f.phones:
        names = ", ".join(p.get("name", "Phone") for p in f.phones)
        out.append(Check("phone", OK, f"Phone paired: {names}"))
    else:
        out.append(Check(
            "phone", PROBLEM, "No phone paired",
            "Pair your phone once in GNOME Settings › Bluetooth (on the phone: "
            "Settings › Connected devices › Pair new device). On Android, "
            "allow contact sharing when it asks.",
            "open_bluetooth", "Open Bluetooth settings"))
    return tuple(out)


# ── WirePlumber configuration ────────────────────────────────────────────────

_ROLES_RE = re.compile(r"bluez5\.roles\"?\]?\s*=\s*\"?\[([^\]]*)\]")


def _conf_dirs(home: Path) -> list[Path]:
    return [Path("/usr/share/wireplumber/wireplumber.conf.d"),
            Path("/etc/wireplumber/wireplumber.conf.d"),
            home / ".config/wireplumber/wireplumber.conf.d"]


def roles_claim_hf(home: Optional[Path] = None) -> Optional[bool]:
    """Does WirePlumber's configuration claim hfp_hf? None = no setting found
    (WirePlumber's built-in default, which claims it)."""
    home = home or Path.home()
    frags: dict[str, Path] = {}
    for d in _conf_dirs(home):          # later directories override same names
        if d.is_dir():
            for p in d.glob("*.conf"):
                frags[p.name] = p
    roles = None
    for name in sorted(frags):          # fragments apply in name order
        try:
            text = frags[name].read_text(errors="ignore")
        except OSError:
            continue
        text = "\n".join(l.split("#", 1)[0] for l in text.splitlines())
        for m in _ROLES_RE.finditer(text):
            roles = m.group(1).split()
    return None if roles is None else "hfp_hf" in roles


def wireplumber_major_minor(run: Callable = subprocess.run) -> tuple[int, int]:
    try:
        out = run(["wireplumber", "--version"], capture_output=True, text=True,
                  timeout=5).stdout
        m = re.search(r"libwireplumber (\d+)\.(\d+)", out)
        if m:
            return int(m.group(1)), int(m.group(2))
    except (OSError, subprocess.SubprocessError):
        pass
    return (0, 5)


def fix_path(home: Optional[Path] = None, version: tuple = (0, 5)) -> Path:
    home = home or Path.home()
    if version < (0, 5):
        return home / ".config/wireplumber/bluetooth.lua.d/51-omnihook.lua"
    return home / ".config/wireplumber/wireplumber.conf.d" / FIX_NAME


def apply_calls_fix(home: Optional[Path] = None,
                    run: Callable = subprocess.run) -> tuple[bool, str]:
    """Write the WirePlumber setting and restart WirePlumber.
    Returns (ok, message for the user)."""
    version = wireplumber_major_minor(run)
    path = fix_path(home, version)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(FIX_TEXT_LUA if version < (0, 5) else FIX_TEXT)
    except OSError as e:
        logger.error("Set-up fix: could not write %s: %s", path, e)
        return False, f"Couldn't write {path}: {e.strerror or e}"
    logger.info("Set-up fix: wrote %s; restarting WirePlumber", path)
    try:
        r = run(["systemctl", "--user", "restart", "wireplumber"],
                capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        return False, f"Saved the setting, but couldn't restart WirePlumber ({e}). Log out and back in."
    if r.returncode != 0:
        detail = (r.stderr or "").strip().splitlines()[-1:] or [""]
        return False, ("Saved the setting, but couldn't restart WirePlumber "
                       f"({detail[0]}). Log out and back in to apply it.")
    return True, "Fixed: OmniHook now has the phone-call role."
