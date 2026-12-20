"""
AppState — the single observable model the presentation layer binds to.

HandsFreeApp (the controller) is the only writer. Views read properties and
listen to `changed(field)`; they never talk to Bluetooth, PipeWire or the
store's write APIs directly. Everything here is plain data — no Qt widgets.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Optional

from PyQt6.QtCore import QObject, pyqtSignal


class Connection(str, Enum):
    BT_OFF = "bt_off"
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"


class CallPhase(str, Enum):
    IDLE = "idle"
    INCOMING = "incoming"
    DIALING = "dialing"
    ACTIVE = "active"


@dataclass(frozen=True)
class CallInfo:
    phase: CallPhase = CallPhase.IDLE
    number: str = ""
    name: str = ""                    # contact display name, if known
    contact_id: Optional[int] = None
    direction: str = ""               # incoming | outgoing
    started_at: Optional[float] = None  # monotonic; set when ACTIVE (or dialing)
    dtmf: str = ""                    # digits sent this call
    held: bool = False                # call is on hold (HFP callheld)
    extension: str = ""               # extension still to send ("" once sent)
    extension_mode: str = ""          # pause (automatic) | wait (user sends)

    def duration(self, now: Optional[float] = None) -> int:
        if self.started_at is None:
            return 0
        return max(0, int((now or time.monotonic()) - self.started_at))


@dataclass(frozen=True)
class PhoneStatus:
    battery: Optional[int] = None     # 0–5 (HFP battchg)
    signal: Optional[int] = None      # 0–5
    service: Optional[bool] = None
    roaming: Optional[bool] = None
    charging: Optional[bool] = None   # HFP does not report it; None = unknown

    @property
    def battery_percent(self) -> Optional[int]:
        return None if self.battery is None else round(self.battery * 20)


@dataclass(frozen=True)
class PhoneFeatures:
    """What the connected phone supports (from the HFP handshake).

    hd_voice is *capability* (both sides can do mSBC); the codec actually in
    use on a call is in AppState.audio_link / codec.
    """
    known: bool = False
    hd_voice: bool = False
    hold: bool = False
    three_way: bool = False
    voice_recognition: bool = False


@dataclass(frozen=True)
class AudioSelection:
    output: str = ""
    input: str = ""
    volume: int = 80
    ring_volume: int = 80
    mic_sensitivity: int = 100


@dataclass(frozen=True)
class SyncStatus:
    running: bool = False
    total: int = 0
    last_error: str = ""
    last_done: Optional[float] = None  # wall-clock time


class AppState(QObject):
    """Observable application state. `changed` carries the field name."""

    changed = pyqtSignal(str)
    contacts_changed = pyqtSignal()
    calls_changed = pyqtSignal()          # call log rows changed

    FIELDS = ("connection", "device_name", "device_path", "devices", "phone",
              "call", "muted", "notifications_muted", "missed_calls", "unread_messages", "messages_on", "sync",
              "audio", "audio_link", "region", "codec", "features", "last_dialled",
              # multi-call (telephony.manager.CallManager is their only writer)
              "calls", "call_ops", "pending_op", "call_error", "capabilities",
              # set-up check (core.setup_controller is its only writer)
              "setup",
              # Messages font and size: (family, px), set by Settings
              "messages_text")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.connection: Connection = Connection.DISCONNECTED
        self.device_name: str = ""
        self.device_path: str = ""
        self.devices: list[dict] = []
        self.phone: PhoneStatus = PhoneStatus()
        self.call: CallInfo = CallInfo()
        self.muted: bool = False
        self.notifications_muted: bool = False
        self.missed_calls: int = 0
        self.unread_messages: int = 0         # Google Messages, from its page title
        self.messages_on: bool = False        # Messages is set up (paired) here
        self.sync: SyncStatus = SyncStatus()
        self.audio: AudioSelection = AudioSelection()
        self.audio_link: dict = {}
        self.region: str = ""
        self.codec: int = 1
        self.features: PhoneFeatures = PhoneFeatures()
        self.last_dialled: str = ""
        self.calls: tuple = ()             # telephony.model.CallSession, by HFP index
        self.call_ops: dict = {}           # key -> telephony.capabilities.Operation
        self.pending_op: str = ""
        self.call_error: str = ""
        from telephony.capabilities import Capabilities
        self.capabilities = Capabilities()
        from core.services.setup_check import SetupReport
        self.setup = SetupReport()
        self.messages_text: tuple = ()

    def set(self, name: str, value) -> None:
        if name not in self.FIELDS:
            raise AttributeError(name)
        if getattr(self, name) == value:
            return
        setattr(self, name, value)
        self.changed.emit(name)

    def update(self, name: str, **changes) -> None:
        """Replace fields of a frozen dataclass property, e.g. update("phone", battery=3)."""
        self.set(name, replace(getattr(self, name), **changes))

    # ── Convenience ──────────────────────────────────────────────────────────
    @property
    def connected(self) -> bool:
        return self.connection == Connection.CONNECTED

    @property
    def in_call(self) -> bool:
        return self.call.phase != CallPhase.IDLE

    def dial_blocker(self) -> str:
        """Why a call can't be placed right now ("" if it can)."""
        if self.connection == Connection.BT_OFF:
            return "Bluetooth is off"
        if self.connection == Connection.CONNECTING:
            return "Connecting to your phone…"
        if not self.connected:
            return "Connect your phone to place calls"
        if self.in_call:
            return "A call is already in progress"
        return ""
