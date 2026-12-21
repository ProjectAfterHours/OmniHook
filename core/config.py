"""
Configuration management — loads from ~/.config/omnihook/config.toml
Falls back to defaults if file doesn't exist.
"""
from __future__ import annotations

import os
import logging
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

from core.brand import APP_ID

CONFIG_DIR = Path.home() / ".config" / APP_ID
CONFIG_FILE = CONFIG_DIR / "config.toml"
DB_FILE = CONFIG_DIR / "contacts.db"
LOG_FILE = CONFIG_DIR / f"{APP_ID}.log"


@dataclass
class BluetoothConfig:
    adapter: str = "hci0"
    auto_connect: bool = True
    preferred_codec: str = "msbc"  # "msbc" or "cvsd"
    known_devices: list = field(default_factory=list)  # [{"path": ..., "name": ..., "address": ...}]


@dataclass
class AudioConfig:
    sco_routing: str = "pipewire"  # "pipewire" or "alsa_direct"
    mic_gain: int = 10
    speaker_gain: int = 10
    # pactl short node names for the headset used during calls.
    # Empty string = use system default.
    call_output_device: str = ""   # sink  — what the user hears
    call_input_device:  str = ""   # source — user's microphone
    call_volume: int = 80          # 0-100 %
    ring_volume: int = 80          # 0-100 %
    mic_sensitivity: int = 80      # 0-100 % — pactl source volume during calls
    echo_cancel: bool = True       # WebRTC echo cancellation (speakers → mic)


@dataclass
class PBAPConfig:
    sync_on_connect: bool = True
    sync_interval_hours: int = 24


@dataclass
class VoIPConfig:
    enabled: bool = True
    poll_interval_seconds: float = 2.0
    process_names: list[str] = field(default_factory=lambda: [
        "zoom", "ZoomPhone", "teams", "ms-teams", "slack",
        "discord", "webex", "skype", "meet",
    ])


@dataclass
class DialConfig:
    # ISO 3166 region ("US", "BG", "GB"…) used to interpret national numbers.
    # Empty = not chosen yet: the app asks on first run (suggesting the OS
    # locale) and, until then, dials numbers exactly as typed.
    region: str = ""
    # True when region was migrated from the legacy country_code setting and
    # that value was the old shipped default ("359"), so it may never have
    # been the user's choice — the app asks the user to confirm it.
    region_needs_confirmation: bool = False
    # Legacy (≤ v1.2.6). Read only for migration; no longer used for dialing.
    country_code: str = ""
    strip_leading_zero: bool = True


@dataclass
class UIConfig:
    show_main_window_on_start: bool = False
    call_popup_timeout_seconds: int = 30
    theme: str = "VS Code Dark"       # legacy (classic UI)
    theme_mode: str = ""              # system | light | dark (new UI); "" = derive from theme
    shell: str = "next"               # next (OmniHook's) | classic (the original HandsFree window)
    # New interface only
    start_page: str = "recents"       # recents | contacts | favorites | dialer | messages | last
    start_mode: str = "full"          # full | compact | tray
    close_to_tray: bool = True        # closing the window keeps OmniHook running
    compact_on_call: bool = False     # switch to the compact window during calls
    compact_on_top: bool = False      # keep the compact window above others (X11 only)
    sidebar_width: int = 0            # dragged width of the sidebar; 0 = follows the text size


@dataclass
class IntelligenceConfig:
    """Local call intelligence. Everything runs on this computer."""
    voice_dial: bool = True           # microphone button in the dialer (needs the speech model)
    save_transcripts: bool = False    # keep what was heard in the log (off = nothing kept)


@dataclass
class Config:
    bluetooth: BluetoothConfig = field(default_factory=BluetoothConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    pbap: PBAPConfig = field(default_factory=PBAPConfig)
    voip: VoIPConfig = field(default_factory=VoIPConfig)
    dial: DialConfig = field(default_factory=DialConfig)
    ui: UIConfig = field(default_factory=UIConfig)
    intelligence: IntelligenceConfig = field(default_factory=IntelligenceConfig)

    @classmethod
    def load(cls) -> "Config":
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        cfg = cls()
        if CONFIG_FILE.exists():
            try:
                cfg._load_toml()
            except Exception as e:
                logger.warning("Failed to load config: %s — using defaults", e)
        else:
            cfg._write_defaults()
        cfg._load_known_devices()
        return cfg

    def _load_toml(self):
        try:
            import tomllib  # Python 3.11+
        except ImportError:
            try:
                import tomli as tomllib  # pip install tomli
            except ImportError:
                logger.warning("No TOML library available; using defaults.")
                return

        with open(CONFIG_FILE, "rb") as f:
            data = tomllib.load(f)

        bt = data.get("bluetooth", {})
        self.bluetooth.adapter = bt.get("adapter", self.bluetooth.adapter)
        self.bluetooth.auto_connect = bt.get("auto_connect", self.bluetooth.auto_connect)
        self.bluetooth.preferred_codec = bt.get("preferred_codec", self.bluetooth.preferred_codec)
        self.bluetooth.known_devices = bt.get("known_devices", self.bluetooth.known_devices)

        au = data.get("audio", {})
        self.audio.sco_routing = au.get("sco_routing", self.audio.sco_routing)
        self.audio.mic_gain = au.get("mic_gain", self.audio.mic_gain)
        self.audio.speaker_gain = au.get("speaker_gain", self.audio.speaker_gain)
        self.audio.call_output_device = au.get("call_output_device", self.audio.call_output_device)
        self.audio.call_input_device  = au.get("call_input_device",  self.audio.call_input_device)
        self.audio.call_volume        = au.get("call_volume",        self.audio.call_volume)
        self.audio.ring_volume        = au.get("ring_volume",        self.audio.ring_volume)
        self.audio.echo_cancel        = bool(au.get("echo_cancel",   self.audio.echo_cancel))
        self.audio.mic_sensitivity    = au.get("mic_sensitivity",    self.audio.mic_sensitivity)

        pb = data.get("pbap", {})
        self.pbap.sync_on_connect = pb.get("sync_on_connect", self.pbap.sync_on_connect)
        self.pbap.sync_interval_hours = pb.get("sync_interval_hours", self.pbap.sync_interval_hours)

        vo = data.get("voip", {})
        self.voip.enabled = vo.get("enabled", self.voip.enabled)
        self.voip.poll_interval_seconds = vo.get("poll_interval_seconds", self.voip.poll_interval_seconds)
        self.voip.process_names = vo.get("process_names", self.voip.process_names)

        di = data.get("dial", {})
        self.dial.country_code = str(di.get("country_code", self.dial.country_code) or "")
        self.dial.strip_leading_zero = di.get("strip_leading_zero", self.dial.strip_leading_zero)
        self.dial.region = str(di.get("region", "") or "").upper()
        self._migrate_dial_region()

        ui = data.get("ui", {})
        self.ui.show_main_window_on_start = ui.get("show_main_window_on_start", self.ui.show_main_window_on_start)
        self.ui.call_popup_timeout_seconds = ui.get("call_popup_timeout_seconds", self.ui.call_popup_timeout_seconds)
        self.ui.theme = ui.get("theme", self.ui.theme)
        self.ui.theme_mode = str(ui.get("theme_mode", self.ui.theme_mode) or "")
        self.ui.shell = str(ui.get("shell", self.ui.shell) or "classic")
        self.ui.start_page = str(ui.get("start_page", self.ui.start_page) or "recents")
        self.ui.start_mode = str(ui.get("start_mode", self.ui.start_mode) or "full")
        for key in ("close_to_tray", "compact_on_call", "compact_on_top"):
            if isinstance(ui.get(key), bool):
                setattr(self.ui, key, ui[key])
        if isinstance(ui.get("sidebar_width"), int) and not isinstance(ui.get("sidebar_width"), bool):
            self.ui.sidebar_width = max(0, ui["sidebar_width"])

        intel = data.get("intelligence", {})
        for key in ("voice_dial", "save_transcripts"):
            if isinstance(intel.get(key), bool):
                setattr(self.intelligence, key, intel[key])

    def _write_defaults(self):
        """Write a commented default config file for the user to edit."""
        CONFIG_FILE.write_text("""\
[bluetooth]
adapter = "hci0"
auto_connect = true
preferred_codec = "msbc"   # "msbc" (wideband) or "cvsd"

[audio]
sco_routing = "pipewire"   # "pipewire" or "alsa_direct"
mic_gain = 10              # 0-15
speaker_gain = 10          # 0-15
# pactl short node name for the headset to use during calls.
# Leave empty to use the system default.
call_output_device = ""    # sink  — what you hear during a call
call_input_device  = ""    # source — your microphone during a call
call_volume = 80           # 0-100 %
ring_volume = 80           # 0-100 %
mic_sensitivity = 80       # 0-100 % (150 = +50 % boost)
# Cancel speaker sound picked up by the mic (needed for speakers + desk mic)
echo_cancel = true

[pbap]
sync_on_connect = true
sync_interval_hours = 24

[voip]
enabled = true
poll_interval_seconds = 2
process_names = ["zoom", "teams", "webex", "slack", "discord", "skype"]

[dial]
# Your country/region as a two-letter code (e.g. "US", "CA", "GB", "BG").
# Used to understand numbers typed without a +country code. Chosen on first
# run; leave empty to dial numbers exactly as typed.
region = ""

[ui]
show_main_window_on_start = false
call_popup_timeout_seconds = 30
""")
        logger.info("Default config written to %s", CONFIG_FILE)

    def _migrate_dial_region(self):
        """Derive [dial] region from the legacy country_code setting (≤ v1.2.6)."""
        from core.dialing import is_valid_region, region_from_country_code
        if is_valid_region(self.dial.region):
            return
        self.dial.region = ""
        legacy = region_from_country_code(self.dial.country_code) if self.dial.country_code else None
        if legacy:
            self.dial.region = legacy
            # "359" was written by the old default template whether or not the
            # user is in Bulgaria; keep it, but ask the user to confirm.
            self.dial.region_needs_confirmation = (self.dial.country_code.strip() == "359")
            logger.info("Migrated dial country_code=%s → region=%s%s", self.dial.country_code,
                        legacy, " (needs confirmation)" if self.dial.region_needs_confirmation else "")

    def save_dial_region(self, region: str):
        """Persist the user's region choice to [dial] region in config.toml."""
        self.dial.region = region.upper()
        self.dial.region_needs_confirmation = False
        set_config_value("dial", "region", self.dial.region)

    def remember_device(self, path: str, name: str, address: str):
        """Add or update a device in the known_devices list and persist it.
        The list is kept in order of use: the last entry is the phone that
        connected most recently (OmniHook connects to it at startup)."""
        for d in self.bluetooth.known_devices:
            if d.get("path") == path:
                d["name"] = name
                d["address"] = address
                self.bluetooth.known_devices.remove(d)
                self.bluetooth.known_devices.append(d)
                self._save_known_devices()
                return
        self.bluetooth.known_devices.append({"path": path, "name": name, "address": address})
        self._save_known_devices()

    def _save_known_devices(self):
        """Persist only the known_devices list by rewriting a small sidecar file."""
        import json
        sidecar = CONFIG_DIR / "known_devices.json"
        try:
            sidecar.write_text(json.dumps(self.bluetooth.known_devices, indent=2))
        except OSError as e:
            logger.warning("Could not save known_devices: %s", e)

    def _load_known_devices(self):
        import json
        sidecar = CONFIG_DIR / "known_devices.json"
        if sidecar.exists():
            try:
                self.bluetooth.known_devices = json.loads(sidecar.read_text())
            except Exception as e:
                logger.warning("Could not load known_devices: %s", e)


# ── Simple key/value preferences (runtime-mutable, not in config.toml) ────────

def set_config_value(section: str, key: str, value) -> None:
    """Set key = value inside [section] of config.toml, preserving everything else.

    Only the named section is touched; the line is replaced if present there,
    otherwise appended to the section (the section is created if missing).
    """
    import re
    if isinstance(value, bool):
        rendered = "true" if value else "false"
    elif isinstance(value, (int, float)):
        rendered = str(value)
    else:
        rendered = '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'
    line = f"{key} = {rendered}"
    text = CONFIG_FILE.read_text() if CONFIG_FILE.exists() else ""
    sec = re.search(rf"^\[{re.escape(section)}\][ \t]*$", text, re.MULTILINE)
    if not sec:
        text = text.rstrip("\n") + f"\n\n[{section}]\n{line}\n"
    else:
        start = sec.end()
        nxt = re.search(r"^\[", text[start:], re.MULTILINE)
        end = start + nxt.start() if nxt else len(text)
        body = text[start:end]
        pat = re.compile(rf"^{re.escape(key)}[ \t]*=.*$", re.MULTILINE)
        if pat.search(body):
            body = pat.sub(lambda _m: line, body, count=1)
        else:
            body = body.rstrip("\n") + f"\n{line}\n" + ("\n" if nxt else "")
        text = text[:start] + body + text[end:]
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(text)


_PREFS_FILE = CONFIG_DIR / "prefs.json"


def load_pref(key: str, default=None):
    """Read one user preference from prefs.json. Returns default if missing."""
    try:
        import json
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        if _PREFS_FILE.exists():
            return json.loads(_PREFS_FILE.read_text()).get(key, default)
    except Exception:
        pass
    return default


def save_pref(key: str, value) -> None:
    """Write one user preference to prefs.json."""
    import json
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        data: dict = {}
        if _PREFS_FILE.exists():
            try:
                data = json.loads(_PREFS_FILE.read_text())
            except Exception:
                pass
        data[key] = value
        _PREFS_FILE.write_text(json.dumps(data, indent=2))
    except Exception as e:
        logger.warning("Could not save pref %s: %s", key, e)