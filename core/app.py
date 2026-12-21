"""
HandsFreeApp — the central coordinator.

Threading model:
  Main thread:  Qt event loop (all UI)
  GLib thread:  BlueZ D-Bus callbacks (HfpProfileManager._dbus_thread)
  SLC thread:   Per-connection blocking RFCOMM I/O (SLCConnection._thread)
  VoIP thread:  Periodic polling (VoIPDetector._thread)
  PBAP thread:  Contact sync (ContactSyncWorker, runs once per connection)

All cross-thread communication goes through Qt signals (queued connections).
"""
from __future__ import annotations

import logging
import platform
import threading
import time
from typing import Optional

from PyQt6.QtCore import QMetaObject, QObject, Qt, pyqtSignal, pyqtSlot
from PyQt6.QtWidgets import QApplication, QMessageBox

from audio.manager import AudioManager
from contacts.store import ContactStore
from core.config import Config, DB_FILE
from voip.detector import VoIPDetector

logger = logging.getLogger(__name__)

_DEVICE_REFRESH_MS = 10_000   # how often to poll BlueZ for connected device list


class _Bridge(QObject):
    """
    Thin Qt object used to cross thread boundaries safely.
    All signals are declared here; slots execute on the Qt main thread.
    """
    sig_connecting = pyqtSignal(str)        # device_name
    sig_connect_failed = pyqtSignal()       # connection attempt failed being dialled
    sig_connected = pyqtSignal(str, str)    # device_path, device_name
    sig_disconnected = pyqtSignal(str)      # device_path
    sig_ring = pyqtSignal(str)              # caller_number
    sig_call_active = pyqtSignal()
    sig_call_ended = pyqtSignal()
    sig_codec = pyqtSignal(int)             # codec (1=CVSD, 2=mSBC)
    sig_voip_started = pyqtSignal()
    sig_voip_ended = pyqtSignal()
    sig_sync_started = pyqtSignal()
    sig_sync_done = pyqtSignal(int)         # number of contacts synced
    sig_sync_error = pyqtSignal(str)        # human-readable error message
    sig_sync_paused = pyqtSignal()          # stopped for a call; runs again after it
    sig_devices_ready = pyqtSignal(object)  # list[dict] of paired devices
    sig_dial_error = pyqtSignal()
    sig_bt_powered = pyqtSignal(bool)       # True = adapter on, False = off
    sig_indicator = pyqtSignal(str, str, int)  # device_path, name, value (battchg/signal/…)
    sig_call_event = pyqtSignal(str, str, dict)  # device_path, kind, data (multi-call)
    sig_registration = pyqtSignal(str, str)  # set-up check: HFP registration (status, detail)


class HandsFreeApp(QObject):
    """
    Owns all subsystems. Wires everything together.
    """

    def __init__(self, qt_app: QApplication):
        super().__init__()
        self._qt_app = qt_app
        self._cfg = Config.load()
        self._store = ContactStore(DB_FILE)
        self._audio = AudioManager()
        from audio.ringer import Ringer
        self._ringer = Ringer()
        self._pbap_lock = threading.Lock()  # prevents concurrent PBAP syncs

        self._bridge = _Bridge()
        self._current_device_path: Optional[str] = None
        self._current_device_name: Optional[str] = None
        self._active_codec = 1
        self._ring_number: str = ""
        self._last_dialled: str = ""
        self._indicators: dict[str, dict[str, int]] = {}
        self._reconnect_once: str = ""
        self._handshake_retries: dict[str, int] = {}   # drops before setup finished
        self._popup = None
        self._call_log_id: Optional[int] = None
        self._reconnect_timer: Optional[threading.Timer] = None
        self._manual_disconnect: bool = False  # suppress auto-reconnect after user-initiated disconnect
        self._call_start_time: Optional[float] = None
        self._call_was_active: bool = False   # True once _on_call_active fires

        from core.state import AppState
        self._state = AppState()
        self._state.region = self._cfg.dial.region
        self._link_timer = None
        from telephony.manager import CallManager
        self._calls = CallManager(self._state, hfp=self._hfp_target, identify=self._identify,
                                  dial=self._dial_additional)

        self._init_ui()
        self._connect_bridge_signals()
        self._apply_saved_audio_settings()
        self._window.apply_theme(self._cfg.ui.theme)

    @property
    def uses_next_ui(self) -> bool:
        return self._popup_cls is not None

    def show_window(self):
        if hasattr(self._window, "restore_presentation"):
            self._window.restore_presentation()
            return
        self._window.show()
        self._window.raise_()
        self._window.activateWindow()

    def open_number(self, number: str):
        """A phone link: show the window with the number in the Dialer, ready to call."""
        if not number:
            return
        logger.info("Phone link: opening the Dialer")
        self.show_window()
        if hasattr(self._window, "prefill_dialer"):
            self._window.prefill_dialer(number)

    def start(self, show_window: Optional[bool] = None):
        """Called after Qt app is set up. Starts all background services.

        show_window: None = follow [ui] show_main_window_on_start; True = show.
        """
        self._start_bluetooth()
        self._start_voip_detector()

        if self.uses_next_ui and show_window is not False:
            self._window.start_presentation()
        elif show_window or (show_window is None and self._cfg.ui.show_main_window_on_start):
            self._window.show()

        if not self._cfg.dial.region or self._cfg.dial.region_needs_confirmation:
            from PyQt6.QtCore import QTimer
            QTimer.singleShot(800, self._ask_region)

        if not self.uses_next_ui:
            self._tray.show_notification(
                "OmniHook ready",
                "Waiting for Bluetooth connection…",
            )

    # ── Initialisation helpers ────────────────────────────────────────────────

    def _use_next_ui(self) -> bool:
        import os
        choice = os.environ.get("HANDSFREE_UI") or self._cfg.ui.shell
        return choice == "next"

    def _init_ui(self):
        if self._use_next_ui():
            from ui.shell.main_window import ShellWindow as MainWindow
            from ui.shell.tray import ShellTray as TrayIcon
            from ui.shell.incoming import IncomingCallWindow
            self._popup_cls = IncomingCallWindow
            logger.info("Using the new OmniHook interface")
        else:
            from ui.main_window import MainWindow
            from ui.tray import TrayIcon
            self._popup_cls = None

        if self._popup_cls:
            self._window = MainWindow(self._store, self._state, self._cfg)
            if getattr(self._window, "ctx", None) is not None:
                self._window.ctx.call_levels = self._audio.take_levels
        else:
            self._window = MainWindow(self._store)
        self._tray = TrayIcon()
        if hasattr(self._tray, "bind_state"):
            self._tray.bind_state(self._state)
        if hasattr(self._tray, "bind_shell"):
            self._tray.bind_shell(self._window)
        if hasattr(self._window, "answer_requested"):
            self._window.quit_requested.connect(self._on_quit)
            self._window.answer_requested.connect(self._on_answer)
            self._window.decline_requested.connect(self._on_reject)
            self._window.region_changed.connect(self._on_region_changed)
            self._window.echo_cancel_changed.connect(self._on_echo_cancel_changed)
            self._window.ui_option_changed.connect(self._on_ui_option_changed)
            self._window.hold_requested.connect(self._on_hold_requested)
            self._window.call_op_requested.connect(self._calls.execute)
            self._window.add_call_requested.connect(self._calls.add_call)
            self._window.send_extension_requested.connect(self._send_extension)
            self._window.reconnect_requested.connect(self._on_reconnect_requested)

        # Window signals → app
        self._window.dial_requested.connect(self._on_dial_requested)
        self._window.sync_requested.connect(self._trigger_pbap_sync)
        self._window.connect_requested.connect(self._on_connect_device_requested)
        self._window.disconnect_requested.connect(self._on_disconnect_requested)
        self._window.bt_power_on_requested.connect(self._on_bt_power_on_requested)
        self._window.bt_power_off_requested.connect(self._on_bt_power_off_requested)
        self._window.audio_output_changed.connect(self._on_audio_output_changed)
        self._window.audio_input_changed.connect(self._on_audio_input_changed)
        self._window.volume_changed.connect(self._on_volume_changed)
        self._window.ring_volume_changed.connect(self._on_ring_volume_changed)
        self._window.mic_sensitivity_changed.connect(self._on_mic_sensitivity_changed)
        self._window.theme_changed.connect(self._on_theme_changed)
        self._window.hangup_requested.connect(self._on_hangup)
        self._window.mute_requested.connect(self._on_mute_requested)
        self._window.dtmf_requested.connect(self._on_dtmf_requested)
        self._window.mute_btn_clicked.connect(self._on_statusbar_mute_clicked)

        # Tray signals → app
        self._tray.mute_changed.connect(self._on_tray_mute_changed)
        self._tray.action_show_window.connect(self._toggle_window)
        self._tray.action_connect.connect(self._window.show)
        self._tray.action_disconnect.connect(self._on_disconnect_requested)
        self._tray.action_sync_contacts.connect(self._trigger_pbap_sync)
        self._tray.action_answer.connect(self._on_answer)
        self._tray.action_hangup.connect(self._on_hangup)
        self._tray.action_quit.connect(self._on_quit)

        # Refresh devices list periodically
        from PyQt6.QtCore import QTimer
        self._device_refresh_timer = QTimer()
        self._device_refresh_timer.setInterval(_DEVICE_REFRESH_MS)
        self._device_refresh_timer.timeout.connect(self._refresh_devices)
        self._device_refresh_timer.start()

    def _connect_bridge_signals(self):
        """Wire the cross-thread bridge signals to UI slots."""
        b = self._bridge
        b.sig_connected.connect(self._on_connected)
        b.sig_connecting.connect(self._window.on_connecting)
        b.sig_connect_failed.connect(self._window.on_disconnected)
        from core.state import Connection
        b.sig_connecting.connect(lambda name: (
            self._state.set("device_name", name),
            self._state.set("connection", Connection.CONNECTING)))
        b.sig_connect_failed.connect(lambda: self._state.set(
            "connection", Connection.DISCONNECTED if not self._current_device_path
            else Connection.CONNECTED))
        b.sig_sync_started.connect(lambda: self._state.update("sync", running=True, last_error=""))
        b.sig_sync_paused.connect(lambda: self._state.update("sync", running=False))
        self._state.changed.connect(self._on_call_state_for_sync)
        b.sig_devices_ready.connect(lambda devs: self._state.set("devices", list(devs)))
        b.sig_bt_powered.connect(self._on_bt_powered_state)
        b.sig_indicator.connect(self._on_indicator)
        b.sig_call_event.connect(self._on_call_event)
        b.sig_disconnected.connect(self._on_disconnected)
        b.sig_ring.connect(self._on_ring)
        b.sig_call_active.connect(self._on_call_active)
        b.sig_call_ended.connect(self._on_call_ended)
        b.sig_codec.connect(self._on_codec_negotiated)
        b.sig_voip_started.connect(self._on_voip_started)
        b.sig_voip_ended.connect(self._on_voip_ended)
        b.sig_sync_started.connect(self._window.on_sync_started)
        b.sig_sync_done.connect(self._on_sync_done)
        b.sig_sync_error.connect(self._on_sync_error)
        b.sig_devices_ready.connect(self._window.set_devices)
        b.sig_dial_error.connect(self._on_dial_error)
        b.sig_bt_powered.connect(self._window.on_bt_powered)
        from core.setup_controller import SetupController
        self._setup = SetupController(
            self._state, hfp=lambda: getattr(self, "_hfp", None),
            power_on=self._on_bt_power_on_requested,
            voice=lambda: getattr(self._window, "intelligence", None),
            on_ready=lambda: None if self._current_device_path else self._on_reconnect_requested(),
            parent=self)
        b.sig_registration.connect(self._setup.on_registration)
        if hasattr(self._window, "setup_action_requested"):
            self._window.setup_action_requested.connect(self._setup.action)

    def _start_bluetooth(self):
        if platform.system() != "Linux":
            logger.warning("HFP is only supported on Linux in this version.")
            return
        try:
            from bluetooth.hfp_profile import HfpProfileManager
            from audio.msbc import AVAILABLE as _msbc_available
            _want = self._cfg.bluetooth.preferred_codec
            _codec = "msbc" if (_want == "msbc" and _msbc_available) else "cvsd"
            if _want == "msbc" and not _msbc_available:
                logger.warning(
                    "mSBC requested but libsbc not installed — using CVSD. "
                    "Install with: sudo apt-get install libsbc1"
                )
            self._hfp = HfpProfileManager(
                adapter=self._cfg.bluetooth.adapter,
                preferred_codec=_codec,
                on_connected=self._cb_connected,
                on_disconnected=self._cb_disconnected,
                on_ring=self._cb_ring,
                on_call_answered=self._cb_call_answered,
                on_call_ended=self._cb_call_ended,
                on_call_active=self._cb_call_active,
                on_codec_negotiated=self._cb_codec,
                on_dial_error=self._cb_dial_error,
                on_bt_powered=self._cb_bt_powered,
                on_indicator=self._bridge.sig_indicator.emit,
                on_call_event=self._bridge.sig_call_event.emit,
                on_registration=self._bridge.sig_registration.emit,
            )
            self._hfp.start()
            # Delay first refresh so the GLib/D-Bus thread has time to set up _bus
            from PyQt6.QtCore import QTimer
            QTimer.singleShot(1500, self._refresh_devices)
            # The phone usually connects by itself, but not after the computer
            # restarts (it gave up while the computer was off): then connect
            # to the last phone used.
            t = threading.Timer(self.STARTUP_CONNECT_S, self._connect_at_startup)
            t.daemon = True
            t.start()
        except Exception as e:
            logger.exception("Failed to start Bluetooth HFP: %s", e)
            self._hfp = None

    def _start_voip_detector(self):
        if not self._cfg.voip.enabled:
            return
        self._voip = VoIPDetector(
            poll_interval=self._cfg.voip.poll_interval_seconds,
            process_names=set(self._cfg.voip.process_names),
            on_started=lambda: self._bridge.sig_voip_started.emit(),
            on_ended=lambda: self._bridge.sig_voip_ended.emit(),
        )
        self._voip.start()

    # ── Bluetooth callbacks (called from GLib/SLC threads) ────────────────────

    def _cb_connected(self, device_path: str):
        name = self._hfp.get_device_alias(device_path) if self._hfp else device_path
        # Give AudioManager the device context it needs to open the SCO link
        adapter_addr = self._get_adapter_address()
        bus = getattr(self._hfp, "_bus", None)
        self._audio.set_call_context(device_path, adapter_addr, bus)
        if self._hfp is not None:
            self._audio.request_audio = lambda p=device_path: self._hfp.request_audio(p)
        self._bridge.sig_connected.emit(device_path, name)
        if self._cfg.pbap.sync_on_connect and self._should_sync():
            threading.Thread(
                target=self._pbap_sync_thread,
                args=(device_path,),
                daemon=True,
                name="PBAP-Sync",
            ).start()

    # ── Contact sync steps aside for calls ───────────────────────────────────
    # Copying contacts keeps the Bluetooth link busy; a call that starts then
    # can't get HD audio (the phone falls back to standard voice for the rest
    # of the connection). So a call stops the sync, and it runs again after.

    SYNC_AFTER_CALL_S = 5.0

    def _stop_sync_for_call(self):
        """Any thread: a call is starting — stop a contact sync in progress."""
        client = getattr(self, "_pbap_client", None)
        if client is not None and not client.cancelled:
            logger.info("Contact sync paused for the call — it will finish after the call")
            client.cancel()

    def _sync_paused_for_call(self):
        """Sync thread: the sync stopped (or didn't start) because of a call."""
        self._sync_after_call = True
        self._bridge.sig_sync_paused.emit()

    def _on_call_state_for_sync(self, name: str):
        if name != "call":
            return
        if self._state.in_call:
            self._stop_sync_for_call()
        elif getattr(self, "_sync_after_call", False) and self._current_device_path:
            self._sync_after_call = False
            path = self._current_device_path
            logger.info("Call over — finishing the contact sync in %.0f s", self.SYNC_AFTER_CALL_S)
            t = threading.Timer(self.SYNC_AFTER_CALL_S, lambda: (
                not self._state.in_call and self._current_device_path == path
                and self._pbap_sync_thread(path)))
            t.daemon = True
            t.start()

    def _should_sync(self) -> bool:
        """Only sync if we haven't synced in the last hour — prevents reconnect loop spam."""
        last = getattr(self, "_last_sync_time", 0)
        if time.monotonic() - last > 3600:
            return True
        logger.debug("Skipping PBAP sync — synced recently")
        return False

    def _cb_bt_powered(self, powered: bool):
        self._bridge.sig_bt_powered.emit(powered)
        if not powered:
            # Cancel any pending reconnect — there's no adapter to reconnect with
            if self._reconnect_timer:
                self._reconnect_timer.cancel()
                self._reconnect_timer = None

    def _cb_disconnected(self, device_path: str):
        self._audio.clear_call_context()
        self._bridge.sig_disconnected.emit(device_path)

    def _cb_ring(self, number: str):
        self._ring_number = number
        self._bridge.sig_ring.emit(number)

    def _cb_call_answered(self):
        self._bridge.sig_call_active.emit()

    def _cb_call_active(self):
        self._bridge.sig_call_active.emit()

    def _cb_call_ended(self):
        self._bridge.sig_call_ended.emit()

    def _cb_codec(self, codec: int):
        # Set synchronously: the phone opens SCO right after +BCS, and the
        # SCO listener must answer with the matching voice setting.
        self._audio.set_codec(codec)
        self._bridge.sig_codec.emit(codec)

    def _cb_dial_error(self):
        self._bridge.sig_dial_error.emit()

    @pyqtSlot()
    def _on_dial_error(self):
        self._show_dial_error_dialog(self._last_dialled)

    def _show_dial_error_dialog(self, number: str):
        from PyQt6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QPushButton, QVBoxLayout, QHBoxLayout
        from PyQt6.QtGui import QClipboard
        from PyQt6.QtWidgets import QApplication

        dlg = QDialog(self._window)
        dlg.setWindowTitle("Call failed")
        dlg.setMinimumWidth(380)
        layout = QVBoxLayout(dlg)
        layout.setSpacing(12)

        msg = QLabel(
            "<b>iPhone blocked the outgoing call.</b><br><br>"
            "Apple restricts Bluetooth hands-free dialling to CarPlay-certified devices.<br><br>"
            "<b>To make a call:</b><br>"
            "1. Dial the number on your iPhone as normal<br>"
            "2. The audio will automatically come through your computer<br><br>"
            "Or copy the number below and paste it into your iPhone:"
        )
        msg.setWordWrap(True)
        msg.setOpenExternalLinks(False)
        layout.addWidget(msg)

        if number:
            num_row = QHBoxLayout()
            num_label = QLabel(f"<b>{number}</b>")
            num_label.setStyleSheet("font-size: 16px; color: #1a73e8;")
            num_row.addWidget(num_label)
            btn_copy = QPushButton("Copy")
            btn_copy.setFixedWidth(70)
            def _do_copy(checked: bool = False, _n=number, _b=btn_copy):
                QApplication.clipboard().setText(_n)
                _b.setText("Copied ✓")
            btn_copy.clicked.connect(_do_copy)
            num_row.addWidget(btn_copy)
            layout.addLayout(num_row)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        btns.accepted.connect(dlg.accept)
        layout.addWidget(btns)
        dlg.exec()

    # ── Qt slots (always on main thread) ─────────────────────────────────────

    @pyqtSlot(str, str)
    def _on_connected(self, device_path: str, device_name: str):
        self._manual_disconnect = False
        self.__dict__.setdefault("_handshake_retries", {}).pop(device_path, None)
        self._current_device_path = device_path
        self._current_device_name = device_name
        from core.state import Connection, PhoneStatus
        self._state.set("device_path", device_path)
        self._state.set("device_name", device_name)
        self._state.set("connection", Connection.CONNECTED)
        self._replay_indicators(device_path)
        self._calls.on_connected()
        self._tray.set_connected(device_name)
        self._window.on_connected(device_name)
        self._tray.show_notification("OmniHook", f"Connected to {device_name}")
        # Remember this phone so it stays in the dropdown even when offline
        address = device_path.split("/")[-1].replace("_", ":")
        self._cfg.remember_device(device_path, device_name, address)
        self._refresh_devices()
        # If we skipped the sync because it ran recently, restore the synced
        # count on the status bar so it doesn't stay blank after reconnect.
        if not (self._cfg.pbap.sync_on_connect and self._should_sync()):
            total = self._store.count()
            if total > 0:
                self._window.on_sync_done(0, total)

    @pyqtSlot(str)
    def _on_disconnected(self, device_path: str):
        if device_path == self._current_device_path:
            name = self._current_device_name or "phone"
            self._current_device_path = None
            self._current_device_name = None
            from core.state import Connection, PhoneStatus
            self._state.set("connection", Connection.DISCONNECTED)
            self._state.set("phone", PhoneStatus())
            from core.state import PhoneFeatures
            self._state.set("features", PhoneFeatures())
            self._indicators.pop(device_path, None)
            self._calls.on_disconnected()
            self._tray.set_disconnected()
            self._window.on_disconnected()
            if self._reconnect_once == device_path:
                self._reconnect_once = ""
                logger.info("Reconnecting to %s", name)
                from PyQt6.QtCore import QTimer
                QTimer.singleShot(1500, lambda p=device_path: self._on_connect_device_requested(p))
            elif self._manual_disconnect:
                logger.info("Disconnected from %s (manual — auto-reconnect suppressed)", name)
            else:
                logger.info("Disconnected from %s — auto-reconnecting in 3s", name)
                self._schedule_reconnect(device_path)
        elif not self._current_device_path and not self._manual_disconnect:
            self._handshake_dropped(device_path)

    HANDSHAKE_RETRIES = 3

    def _handshake_dropped(self, device_path: str):
        """The phone hung up before the connection finished setting up (it
        stopped answering mid-handshake). The window would otherwise stay on
        "Connecting…" with nothing trying again: show it as disconnected and
        retry a few times, waiting longer each time."""
        from core.state import Connection
        self._state.set("connection", Connection.DISCONNECTED)
        self._window.on_disconnected()
        retries = self.__dict__.setdefault("_handshake_retries", {})
        n = retries.get(device_path, 0) + 1
        retries[device_path] = n
        if n > self.HANDSHAKE_RETRIES:
            logger.warning("The phone keeps dropping while connecting — gave up after %d tries; "
                           "use Connect to try again", self.HANDSHAKE_RETRIES)
            retries.pop(device_path, None)
            return
        delay = 3.0 * 2 ** (n - 1)                  # 3 s, 6 s, 12 s
        logger.info("The phone dropped while connecting — trying again in %.0f s (%d of %d)",
                    delay, n, self.HANDSHAKE_RETRIES)
        self._schedule_reconnect(device_path, delay)

    # Auto-reconnect keeps trying while the phone is away or its Bluetooth is
    # off (3 s, 6 s, 12 s, 24 s, then every minute), for about half an hour.
    RECONNECT_TRIES = 35
    RECONNECT_WAIT_S = 10.0       # for the hands-free link after BlueZ says yes

    def _schedule_reconnect(self, device_path: str, delay: float = 3.0, attempt: int = 1):
        """Auto-reconnect after a short delay (handles iOS idle drops)."""
        if self._reconnect_timer:
            self._reconnect_timer.cancel()
        self._reconnect_gen = getattr(self, "_reconnect_gen", 0) + 1
        self._reconnect_timer = threading.Timer(
            delay, self._reconnect_device, args=(device_path, attempt, self._reconnect_gen)
        )
        self._reconnect_timer.daemon = True
        self._reconnect_timer.start()

    def _reconnect_device(self, device_path: str, attempt: int = 1, gen: int = 0):
        """Called from timer thread — ask BlueZ to reconnect, and try again
        until the hands-free link is really open. BlueZ can answer "connected"
        (the phone's media link came back) while the hands-free link never
        opens; counting that as done left OmniHook disconnected for good."""
        def stale():
            return (self._current_device_path or self._manual_disconnect
                    or (gen and gen != getattr(self, "_reconnect_gen", 0)))
        if stale():
            return  # connected (the phone may connect by itself), or the user took over
        logger.info("Auto-reconnecting to %s (try %d)", device_path, attempt)
        self._connect_device_thread(device_path)
        waited = 0.0
        while waited < self.RECONNECT_WAIT_S:
            if stale():
                return
            time.sleep(0.5)
            waited += 0.5
        if attempt >= self.RECONNECT_TRIES:
            logger.warning("Auto-reconnect gave up after %d tries; use Connect to try again",
                           attempt)
            return
        delay = min(3.0 * 2 ** attempt, 60.0)
        logger.info("Not connected yet — trying again in %.0f s", delay)
        self._schedule_reconnect(device_path, delay, attempt + 1)

    @pyqtSlot(str)
    def _on_ring(self, number: str):
        # Suppress popup if a VoIP call is in progress
        if hasattr(self, "_voip") and self._voip.is_active():
            logger.info("Incoming call suppressed — VoIP in progress")
            # Log as missed
            contact = self._store.lookup_by_number(number)
            self._store.log_call(
                "missed", number,
                time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                contact_id=contact.id if contact else None,
            )
            self._tray.show_notification(
                "Incoming call (suppressed)",
                f"From {number} — VoIP call in progress",
            )
            return

        from core.state import CallInfo, CallPhase
        if self._state.call.phase == CallPhase.INCOMING and self._popup is not None:
            # The phone repeats RING (and caller ID) every few seconds for the
            # same call: update what we know, don't start a new incoming call.
            self._update_ringing_caller(number)
            return

        # Close any existing popup
        if self._popup:
            try:
                self._popup.close()
            except Exception:
                pass

        contact = self._store.lookup_by_number(number)
        self._state.set("call", CallInfo(
            phase=CallPhase.INCOMING, number=number, direction="incoming",
            name=contact.effective_name if contact else "",
            contact_id=contact.id if contact else None))
        if self._popup_cls is not None:
            IncomingCallPopup = self._popup_cls
        else:
            from ui.call_popup import IncomingCallPopup
        self._popup = IncomingCallPopup(
            number=number,
            contact=contact,
            timeout_seconds=self._cfg.ui.call_popup_timeout_seconds,
        )
        self._popup.answered.connect(self._on_answer)
        self._popup.rejected.connect(self._on_reject)
        # GNOME Do Not Disturb: no ringtone, no pop-up; the call still shows
        # in OmniHook, the tray and the notification list.
        from core.services.dnd import do_not_disturb
        quiet = do_not_disturb()
        if quiet:
            logger.info("Do Not Disturb is on: incoming call shown quietly (no ringtone)")
        self._popup.quiet = quiet
        self._popup.show()

        if not quiet and not self._tray.is_muted():
            self._ringer.start(self._ringer.INCOMING)
        self._tray.set_in_call(number)

        # Log as incoming; start_time is set only when the call becomes active
        self._call_log_id = self._store.log_call(
            "incoming", number,
            time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            contact_id=contact.id if contact else None,
        )
        self._call_was_active = False
        self._call_start_time = None

    def _update_ringing_caller(self, number: str, name: str = ""):
        cur = self._state.call
        if number and number != cur.number:
            contact = self._store.lookup_by_number(number)
            from dataclasses import replace as _replace
            self._state.set("call", _replace(cur, number=number,
                            name=contact.effective_name if contact else (name or cur.name),
                            contact_id=contact.id if contact else None))
            if self._call_log_id:
                self._store.update_call_number(self._call_log_id, number,
                                               contact.id if contact else None)
                self._state.calls_changed.emit()
            self._refresh_popup(number, contact)
        elif name and not cur.name and not cur.contact_id:
            from dataclasses import replace as _replace
            self._state.set("call", _replace(cur, name=name))
            self._refresh_popup(cur.number, None)

    def _refresh_popup(self, number, contact):
        p = self._popup
        if p is None:
            return
        p.number = number
        if contact is not None:
            p.contact = contact
        if hasattr(p, "update_caller"):
            p.update_caller(self._state.call.name)

    @pyqtSlot()
    def _on_call_active(self):
        self._ringer.stop()   # stop ringback (outgoing) or ringtone (incoming)
        self._call_was_active = True
        if not self._call_start_time:
            self._call_start_time = time.monotonic()
        from core.state import CallPhase
        prev = self._state.call
        self._state.update("call", phase=CallPhase.ACTIVE,
                           number=prev.number or self._ring_number,
                           direction=prev.direction or "incoming",
                           started_at=time.monotonic())
        self._start_link_poll()
        if self._state.call.extension and self._state.call.extension_mode == "pause":
            from PyQt6.QtCore import QTimer
            QTimer.singleShot(max(1, getattr(self, "_extension_pause", 2)) * 1000,
                              self._send_extension)
        if self._popup is not None and self._popup_cls is not None:
            # New UI: the incoming prompt (notification) goes once answered anywhere
            self._popup.close()
            self._popup = None
        self._tray.set_in_call(self._ring_number)
        self._window.on_call_active(self._ring_number)
        # Run SCO connect in a thread — libc.connect() blocks and would freeze the UI
        threading.Thread(
            target=self._audio.on_call_started,
            args=(self._active_codec,),
            daemon=True,
        ).start()
        # Apply saved mic sensitivity
        src = self._cfg.audio.call_input_device or "@DEFAULT_SOURCE@"
        import subprocess as _sp
        try:
            _sp.run(
                ["pactl", "set-source-volume", src, f"{self._cfg.audio.mic_sensitivity}%"],
                check=False, timeout=5, capture_output=True,
            )
        except Exception:
            pass

    @pyqtSlot()
    def _on_call_ended(self):
        # Guard: may be called twice (user hangup + SLC confirmation)
        if not (self._call_log_id or self._call_start_time or self._ring_number):
            return

        self._ringer.stop()

        if self._popup:
            try:
                self._popup.close()
            except Exception:
                pass
            self._popup = None

        # ── DB writes first, THEN refresh the UI ─────────────────────────────
        if self._call_log_id:
            if self._call_was_active and self._call_start_time:
                duration = int(time.monotonic() - self._call_start_time)
                self._store.update_call_duration(self._call_log_id, duration)
            else:
                self._store.update_call_direction(self._call_log_id, "missed")
                self._tray.add_missed_call()
                self._window.add_missed_call()
                self._state.set("missed_calls", self._state.missed_calls + 1)

            # Back-fill contact_id if it was missing at ring/dial time
            number = self._ring_number or self._last_dialled
            if number:
                contact = self._store.lookup_by_number(number)
                if contact:
                    self._store.update_call_contact(self._call_log_id, contact.id)

        self._tray.set_call_ended()
        self._window.on_call_ended()   # refresh_call_log() runs here — now reads updated rows
        self._audio.on_call_ended()
        self._finish_call_state()

        self._call_log_id = None
        self._call_start_time = None
        self._call_was_active = False
        self._ring_number = ""

    @pyqtSlot(int)
    def _on_codec_negotiated(self, codec: int):
        self._active_codec = codec
        self._state.set("codec", codec)

    @pyqtSlot(str)
    def _on_audio_output_changed(self, sink_name: str):
        self._cfg.audio.call_output_device = sink_name
        self._state.update("audio", output=sink_name)
        self._audio.set_call_devices(sink_name, self._cfg.audio.call_input_device)
        self._save_audio_config()

    @pyqtSlot(str)
    def _on_audio_input_changed(self, source_name: str):
        self._state.update("audio", input=source_name)
        self._cfg.audio.call_input_device = source_name
        self._audio.set_call_devices(self._cfg.audio.call_output_device, source_name)
        self._save_audio_config()

    @pyqtSlot(int)
    def _on_volume_changed(self, pct: int):
        self._cfg.audio.call_volume = pct
        self._state.update("audio", volume=pct)
        self._audio.set_call_volume(pct)
        self._save_audio_config()

    @pyqtSlot(int)
    def _on_ring_volume_changed(self, pct: int):
        self._cfg.audio.ring_volume = pct
        self._state.update("audio", ring_volume=pct)
        self._ringer.set_volume(pct)
        self._save_audio_config()

    @pyqtSlot(int)
    def _on_mic_sensitivity_changed(self, pct: int):
        self._cfg.audio.mic_sensitivity = pct
        self._state.update("audio", mic_sensitivity=pct)
        # Apply immediately if a call is active
        src = self._cfg.audio.call_input_device or "@DEFAULT_SOURCE@"
        import subprocess
        try:
            subprocess.run(
                ["pactl", "set-source-volume", src, f"{pct}%"],
                check=False, timeout=5, capture_output=True,
            )
        except Exception:
            pass
        self._save_audio_config()

    @pyqtSlot(str)
    def _on_theme_changed(self, name: str):
        self._cfg.ui.theme = name
        self._save_ui_config()

    def _save_ui_config(self):
        from core.config import CONFIG_FILE
        import re
        try:
            text = CONFIG_FILE.read_text()
            def _rep(t, key, value):
                quoted = isinstance(value, str)
                new_line = f'{key} = "{value}"' if quoted else f'{key} = {value}'
                pattern = rf'^{re.escape(key)}\s*=.*$'
                if re.search(pattern, t, re.MULTILINE):
                    return re.sub(pattern, new_line, t, flags=re.MULTILINE)
                return re.sub(r'(\[ui\][^\[]*)', rf'\1{new_line}\n', t, count=1)
            text = _rep(text, "theme", self._cfg.ui.theme)
            CONFIG_FILE.write_text(text)
        except Exception as e:
            logger.warning("Could not save ui config: %s", e)

    def _apply_saved_audio_settings(self):
        """Push config values into AudioManager and the Settings UI dropdowns."""
        from core.state import AudioSelection
        a = self._cfg.audio
        self._state.set("audio", AudioSelection(
            output=a.call_output_device, input=a.call_input_device, volume=a.call_volume,
            ring_volume=a.ring_volume, mic_sensitivity=a.mic_sensitivity))
        self._audio.set_echo_cancel(self._cfg.audio.echo_cancel)
        self._audio.set_call_devices(
            self._cfg.audio.call_output_device,
            self._cfg.audio.call_input_device,
        )
        self._audio.set_call_volume(self._cfg.audio.call_volume)
        self._ringer.set_volume(self._cfg.audio.ring_volume)
        # Populate the Settings dropdowns (loads device list from pactl)
        self._window.set_audio_selection(
            self._cfg.audio.call_output_device,
            self._cfg.audio.call_input_device,
            self._cfg.audio.call_volume,
            ring_volume=self._cfg.audio.ring_volume,
            mic_sensitivity=self._cfg.audio.mic_sensitivity,
        )

    def _save_audio_config(self):
        """Persist audio settings back to config.toml."""
        from core.config import CONFIG_FILE
        try:
            text = CONFIG_FILE.read_text()
            import re
            def _replace_or_append(t, key, value):
                quoted = isinstance(value, str)
                new_line = f'{key} = "{value}"' if quoted else f'{key} = {value}'
                pattern = rf'^{re.escape(key)}\s*=.*$'
                if re.search(pattern, t, re.MULTILINE):
                    return re.sub(pattern, new_line, t, flags=re.MULTILINE)
                # Append after [audio] section
                return re.sub(r'(\[audio\][^\[]*)', rf'\1{new_line}\n', t, count=1)

            text = _replace_or_append(text, "call_output_device", self._cfg.audio.call_output_device)
            text = _replace_or_append(text, "call_input_device",  self._cfg.audio.call_input_device)
            text = _replace_or_append(text, "call_volume",        self._cfg.audio.call_volume)
            text = _replace_or_append(text, "ring_volume",        self._cfg.audio.ring_volume)
            text = _replace_or_append(text, "mic_sensitivity",    self._cfg.audio.mic_sensitivity)
            CONFIG_FILE.write_text(text)
        except Exception as e:
            logger.warning("Could not save audio config: %s", e)

    # ── State helpers (new UI) ────────────────────────────────────────────────

    def _finish_call_state(self):
        """Back to idle; never leave the microphone muted after a call."""
        from core.state import CallInfo
        if self._state.muted:
            self._audio.mute_microphone(False)
            self._state.set("muted", False)
        self._stop_link_poll()
        self._state.set("call", CallInfo())
        self._state.calls_changed.emit()

    def _start_link_poll(self):
        from PyQt6.QtCore import QTimer
        if self._link_timer is None:
            self._link_timer = QTimer(self)
            self._link_timer.setInterval(1000)
            self._link_timer.timeout.connect(self._poll_link)
        self._link_timer.start()

    def _stop_link_poll(self):
        if self._link_timer is not None:
            self._link_timer.stop()
        self._poll_link()

    def _poll_link(self):
        try:
            info = self._audio.link_info()
        except Exception:
            info = {}
        if isinstance(info, dict) and info:
            self._state.set("audio_link", info)

    @pyqtSlot(str, str, int)
    def _on_indicator(self, device_path: str, name: str, value: int):
        # The handshake reports these before the phone counts as connected:
        # remember them per device and apply when it does.
        self._indicators.setdefault(device_path, {})[name] = int(value)
        if device_path == self._current_device_path:
            self._apply_indicator(name, int(value))

    def _apply_indicator(self, name: str, value: int):
        from core.state import CallPhase, PhoneFeatures
        st = self._state
        field = {"battchg": "battery", "signal": "signal",
                 "service": "service", "roam": "roaming"}.get(name)
        if field:
            val = bool(value) if field in ("service", "roaming") else value
            st.update("phone", **{field: val})
        elif name == "callheld":
            if st.call.phase in (CallPhase.ACTIVE, CallPhase.DIALING):
                st.update("call", held=value > 0)
        elif name == "ag_features":
            st.set("features", PhoneFeatures(
                known=True, hd_voice=st.features.hd_voice, hold=st.features.hold,
                three_way=bool(value & 1), voice_recognition=bool(value & 4)))
        elif name == "hd_capable":
            st.update("features", known=True, hd_voice=bool(value))
        elif name == "hold_supported":
            st.update("features", known=True, hold=bool(value))
        if name in ("ag_features", "chld_modes"):
            self._update_capabilities()

    def _update_capabilities(self):
        from telephony.capabilities import Capabilities, chld_modes
        ind = self._indicators.get(self._current_device_path or "", {})
        if "ag_features" in ind:
            self._calls.set_capabilities(Capabilities.from_handshake(
                ind["ag_features"], chld_modes(ind.get("chld_modes", 0))))

    @pyqtSlot(str, str, dict)
    def _on_call_event(self, device_path: str, kind: str, data: dict):
        if device_path != self._current_device_path:
            return
        if kind == "caller_name":
            from core.state import CallPhase
            if self._state.call.phase == CallPhase.INCOMING:
                self._update_ringing_caller(data.get("number", ""), data.get("name", ""))
            return
        if kind in ("ccwa", "ring_waiting"):
            if not any(c.status.ringing for c in self._state.calls):
                self._tray.show_notification("Call waiting", self._waiting_caller(data.get("number", "")))
        self._calls.on_event(kind, data)

    def _waiting_caller(self, number: str) -> str:
        if not number:
            return "Unknown caller"
        contact = self._store.lookup_by_number(number)
        return contact.effective_name if contact else number

    def _identify(self, number: str):
        contact = self._store.lookup_by_number(number) if number else None
        return (contact.effective_name, contact.id) if contact else ("", None)

    def _dial_additional(self, number: str):
        """Add caller: the phone holds the current call itself. Logged like any call;
        the current call's session and screen are untouched."""
        number = self._format_dial_number(number)
        logger.info("Adding a call: %s", number)
        self._hfp.dial(number, self._current_device_path)
        contact = self._store.lookup_by_number(number)
        self._store.log_call("outgoing", number,
                             time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                             contact_id=contact.id if contact else None)
        self._state.calls_changed.emit()

    def _hfp_target(self):
        return self._hfp, self._current_device_path

    def _replay_indicators(self, device_path: str):
        for name, value in self._indicators.get(device_path, {}).items():
            self._apply_indicator(name, value)

    @pyqtSlot()
    def _on_hold_requested(self):
        """Hold the call, or resume it (AT+CHLD=2 toggles)."""
        if not (self._hfp and self._state.call.phase == __import__(
                "core.state", fromlist=["CallPhase"]).CallPhase.ACTIVE):
            return
        ops = self._state.call_ops
        if self._state.capabilities.known and ("hold" in ops or "resume" in ops):
            self._calls.execute("hold" if "hold" in ops else "resume")
            return
        logger.info("%s call", "Resuming" if self._state.call.held else "Holding")
        self._hfp.hold(self._current_device_path)   # state follows the phone's callheld

    @pyqtSlot()
    def _send_extension(self):
        """Send the dialled extension as keypad tones, one every 400 ms."""
        ext = self._state.call.extension
        if not ext or not self._state.in_call:
            return
        self._state.update("call", extension="")
        from PyQt6.QtCore import QTimer
        logger.info("Sending extension (%d digits)", len(ext))
        for i, d in enumerate(ext):
            QTimer.singleShot(400 * i, lambda d=d: self._on_dtmf_requested(d))

    @pyqtSlot()
    def _on_reconnect_requested(self):
        """Connect the current (or last) phone; if connected, drop and reconnect."""
        path = self._current_device_path
        if path:
            self._reconnect_once = path
            self._on_disconnect_requested()
            return
        devs = self._state.devices
        if devs:
            live = [d for d in devs if not d.get("offline")]
            self._on_connect_device_requested((live or devs)[0]["path"])

    @pyqtSlot(bool)
    def _on_bt_powered_state(self, on: bool):
        from core.state import Connection
        if not on:
            self._state.set("connection", Connection.BT_OFF)
        elif self._state.connection == Connection.BT_OFF:
            self._state.set("connection", Connection.DISCONNECTED)

    @pyqtSlot(str)
    def _on_region_changed(self, region: str):
        from core.dialing import is_valid_region
        if is_valid_region(region):
            self._cfg.save_dial_region(region)
            self._state.set("region", self._cfg.dial.region)

    @pyqtSlot(bool)
    def _on_echo_cancel_changed(self, enabled: bool):
        from core.config import set_config_value
        self._cfg.audio.echo_cancel = bool(enabled)
        self._audio.set_echo_cancel(bool(enabled))
        set_config_value("audio", "echo_cancel", bool(enabled))

    @pyqtSlot(str, object)
    def _on_ui_option_changed(self, key: str, value):
        from core.config import set_config_value
        if key == "theme_mode":
            self._cfg.ui.theme_mode = str(value)
        elif key == "start_minimised":
            self._cfg.ui.show_main_window_on_start = not bool(value)
            set_config_value("ui", "show_main_window_on_start", not bool(value))
            return
        elif key == "shell":
            self._cfg.ui.shell = str(value)
        elif key in ("start_page", "start_mode"):
            setattr(self._cfg.ui, key, str(value))
        elif key == "sidebar_width":
            value = max(0, int(value))
            self._cfg.ui.sidebar_width = value
        elif key in ("close_to_tray", "compact_on_call", "compact_on_top"):
            value = bool(value)
            setattr(self._cfg.ui, key, value)
        elif key.startswith("intelligence."):
            sub = key.split(".", 1)[1]
            if sub in ("voice_dial", "save_transcripts"):
                setattr(self._cfg.intelligence, sub, bool(value))
                set_config_value("intelligence", sub, bool(value))
            return
        else:
            return
        set_config_value("ui", key, value)

    def _ask_region(self):
        """First run (or unconfirmed legacy default): ask the user for their region."""
        from core.dialing import suggest_region
        from ui.region_dialog import RegionDialog
        current = self._cfg.dial.region or suggest_region() or ""
        dlg = RegionDialog(current, migrated=self._cfg.dial.region_needs_confirmation)
        if dlg.exec() and dlg.region:
            self._cfg.save_dial_region(dlg.region)
            self._state.set("region", self._cfg.dial.region)
            logger.info("Dial region set to %s", dlg.region)

    @pyqtSlot()
    def _on_voip_started(self):
        logger.info("VoIP call detected — HFP suppressed")
        self._tray.show_notification(
            "VoIP call active",
            "Bluetooth calls suppressed while in VoIP call",
        )

    @pyqtSlot()
    def _on_voip_ended(self):
        logger.info("VoIP call ended — HFP re-enabled")

    @pyqtSlot(int)
    def _on_sync_done(self, count: int):
        self._contacts_refreshed = True
        self._window.refresh_contacts()
        self._window.refresh_call_log()
        total = self._store.count()
        self._state.set("sync", __import__("core.state", fromlist=["SyncStatus"]).SyncStatus(
            running=False, total=total, last_done=time.time()))
        self._state.contacts_changed.emit()
        self._state.calls_changed.emit()
        self._window.on_sync_done(count, total)
        self._tray.show_notification(
            "Sync complete",
            f"{count} contact{'s' if count != 1 else ''} updated from phone",
        )

    @pyqtSlot(str)
    def _on_sync_error(self, message: str):
        self._state.update("sync", running=False, last_error=message)
        dlg = QMessageBox(self._window)
        dlg.setWindowTitle("Contact sync failed")
        dlg.setIcon(QMessageBox.Icon.Warning)
        dlg.setText(message)
        dlg.exec()

    # ── Actions ───────────────────────────────────────────────────────────────

    def _on_answer(self):
        self._ringer.stop()
        if self._hfp:
            self._hfp.answer(self._current_device_path)

    def _on_reject(self):
        self._ringer.stop()
        if self._hfp:
            self._hfp.reject(self._current_device_path)

    def _on_hangup(self):
        if self._hfp:
            self._hfp.hangup(self._current_device_path)
        if len(self._state.calls) > 1:
            # Other calls go on (the phone ends only the current one): keep the
            # session and its audio, and follow the phone's call list.
            logger.info("Ending the current call; %d other call(s) continue",
                        len(self._state.calls) - 1)
            self._calls.refresh()
            return
        # Reset UI immediately — don't wait for the SLC callback
        self._on_call_ended()

    @pyqtSlot(str)
    def _on_dtmf_requested(self, digit: str):
        if self._hfp:
            logger.info("Keypad tone: %s", digit)
            self._hfp.dtmf(digit, self._current_device_path)
            if self._state.in_call:
                self._state.update("call", dtmf=(self._state.call.dtmf + digit)[-32:])

    @pyqtSlot(bool)
    def _on_mute_requested(self, muted: bool):
        self._audio.mute_microphone(muted)
        self._state.set("muted", bool(muted))

    @pyqtSlot(bool)
    def _on_tray_mute_changed(self, muted: bool):
        logger.info("Notifications %s", "muted" if muted else "unmuted")
        self._window.set_muted(muted)
        self._state.set("notifications_muted", bool(muted))

    def _on_statusbar_mute_clicked(self):
        if self._tray.is_muted():
            self._tray._unmute()
        else:
            self._tray._mute_indefinitely()

    @pyqtSlot(str)
    def _on_dial_requested(self, number: str):
        if not self._hfp or not self._current_device_path:
            QMessageBox.warning(
                self._window, "Not connected",
                "No phone connected via Bluetooth.\nPlease connect your phone first.",
            )
            return

        from core.dialing import prepare_dial
        plan = prepare_dial(number, self._cfg.dial.region)
        number = self._format_dial_number(number)
        self._last_dialled = number
        self._state.set("last_dialled", number)
        self._ring_number = number   # so _on_call_active has the right number
        logger.info("Dialing: %s", number)
        self._stop_sync_for_call()
        self._hfp.dial(number, self._current_device_path)
        self._ringer.start(self._ringer.OUTGOING)

        contact = self._store.lookup_by_number(number)
        self._call_log_id = self._store.log_call(
            "outgoing", number,
            time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            contact_id=contact.id if contact else None,
        )
        self._call_start_time = time.monotonic()
        self._call_was_active = True   # outgoing — treat as active from the start

        from core.state import CallInfo, CallPhase
        self._state.set("call", CallInfo(
            phase=CallPhase.DIALING, number=number, direction="outgoing",
            name=contact.effective_name if contact else "",
            contact_id=contact.id if contact else None,
            extension=plan.extension, extension_mode=plan.extension_mode))
        self._extension_pause = plan.pause_seconds
        self._state.calls_changed.emit()

        # Show in-call screen immediately so user sees End Call + volume controls
        self._window.on_dialling(number)
        self._tray.set_in_call(number)

    def _format_dial_number(self, number: str) -> str:
        """Normalise user input for dialing using the configured region.

        See core/dialing.py: E.164 for ordinary numbers; emergency numbers,
        short codes and * / # service codes are sent exactly as typed.
        """
        from core.dialing import prepare_dial
        plan = prepare_dial(number, self._cfg.dial.region)
        if plan.kind != "e164":
            logger.debug("Dial plan: %s (%s)", plan.number, plan.kind)
        return plan.number

    @pyqtSlot()
    def _trigger_pbap_sync(self):
        if not self._current_device_path or not self._hfp:
            return
        # Get device address from BlueZ
        address = ""
        for d in self._hfp.get_paired_devices():
            if d["path"] == self._current_device_path:
                address = d["address"]
                break
        if address:
            threading.Thread(
                target=self._pbap_sync_thread,
                args=(self._current_device_path,),
                daemon=True,
                name="PBAP-Manual",
            ).start()

    @pyqtSlot(str)
    def _on_connect_device_requested(self, device_path: str):
        """User clicked Connect — ask BlueZ to connect to the device."""
        if not self._hfp:
            return
        self._manual_disconnect = False  # user is actively connecting again
        # Emit connecting signal with device name for UI feedback
        name = next(
            (d["name"] for d in self._hfp.get_paired_devices() if d["path"] == device_path),
            "device",
        )
        self._bridge.sig_connecting.emit(name)
        # Run in a thread — Connect() is slow and blocks until the phone responds.
        threading.Thread(
            target=self._connect_device_thread,
            args=(device_path,),
            daemon=True,
        ).start()

    def _connect_device_thread(self, device_path: str):
        # Use gdbus ConnectProfile for HFP specifically — generic Connect()
        # returns immediately if BLE is already up (iPhone), so HFP never opens.
        # gdbus avoids the dbus-python threading deadlock issue.
        HFP_AG_UUID = "0000111f-0000-1000-8000-00805f9b34fb"
        import subprocess

        for attempt in range(3):
            try:
                result = subprocess.run(
                    [
                        "gdbus", "call", "--system",
                        "--dest", "org.bluez",
                        "--object-path", device_path,
                        "--method", "org.bluez.Device1.ConnectProfile",
                        HFP_AG_UUID,
                    ],
                    timeout=15,
                    capture_output=True,
                    text=True,
                )
                output = (result.stdout + result.stderr).strip()
                if result.returncode == 0:
                    logger.debug("HFP ConnectProfile succeeded")
                    return
                if "AlreadyConnected" in output or "AlreadyExists" in output:
                    logger.debug("HFP ConnectProfile: already connected")
                    return
                if ("InProgress" in output or "br-connection-busy" in output
                        or "br-connection-create-socket" in output):
                    logger.debug("HFP ConnectProfile: busy (attempt %d)", attempt + 1)
                    continue
                logger.error("HFP ConnectProfile failed: %s", output)
                self._bridge.sig_connect_failed.emit()
                return
            except subprocess.TimeoutExpired:
                logger.warning("HFP ConnectProfile timed out (attempt %d)", attempt + 1)

        # All retries exhausted
        self._bridge.sig_connect_failed.emit()

    @pyqtSlot()
    @pyqtSlot()
    def _on_bt_power_on_requested(self):
        threading.Thread(target=self._power_on_bluetooth, daemon=True).start()

    @pyqtSlot()
    def _on_bt_power_off_requested(self):
        threading.Thread(target=self._power_off_bluetooth, daemon=True).start()

    def _power_off_bluetooth(self):
        adapter = self._cfg.bluetooth.adapter
        try:
            import dbus
            bus = dbus.SystemBus()
            props = dbus.Interface(
                bus.get_object("org.bluez", f"/org/bluez/{adapter}"),
                "org.freedesktop.DBus.Properties",
            )
            props.Set("org.bluez.Adapter1", "Powered", dbus.Boolean(False))
            logger.info("Bluetooth adapter powered off")
        except Exception as e:
            logger.error("Could not power off Bluetooth: %s", e)

    def _power_on_bluetooth(self):
        adapter = self._cfg.bluetooth.adapter
        try:
            import dbus
            bus = dbus.SystemBus()
            props = dbus.Interface(
                bus.get_object("org.bluez", f"/org/bluez/{adapter}"),
                "org.freedesktop.DBus.Properties",
            )
            props.Set("org.bluez.Adapter1", "Powered", dbus.Boolean(True))
            logger.info("Bluetooth adapter powered on")
        except Exception as e:
            logger.warning("D-Bus power on failed (%s), trying fallbacks", e)
            import subprocess
            # rfkill unblock (works on all systemd + non-systemd distros)
            try:
                subprocess.run(["rfkill", "unblock", "bluetooth"],
                               capture_output=True, timeout=5)
            except Exception:
                pass
            # bluetoothctl power on — available on any distro with BlueZ
            try:
                subprocess.run(
                    ["bluetoothctl", "power", "on"],
                    capture_output=True, timeout=8,
                )
                logger.info("Bluetooth enabled via bluetoothctl")
                return
            except Exception:
                pass
            # Last resort: hciconfig (deprecated but still present on most distros)
            try:
                subprocess.run(["hciconfig", adapter, "up"],
                               capture_output=True, timeout=5)
                logger.info("Bluetooth enabled via hciconfig")
            except Exception as e2:
                logger.error("Could not power on Bluetooth: %s", e2)

    def _on_disconnect_requested(self):
        if not self._hfp or not self._current_device_path:
            return
        self._manual_disconnect = True
        path = self._current_device_path
        threading.Thread(
            target=self._disconnect_device_thread,
            args=(path,),
            daemon=True,
        ).start()

    def _disconnect_device_thread(self, device_path: str):
        address = device_path.split("/")[-1].replace("dev_", "").replace("_", ":")
        try:
            import subprocess
            result = subprocess.run(
                ["bluetoothctl", "disconnect", address],
                timeout=15,
                capture_output=True,
                text=True,
            )
            if result.returncode != 0:
                logger.error("bluetoothctl disconnect failed: %s", (result.stdout + result.stderr).strip())
        except subprocess.TimeoutExpired:
            logger.warning("bluetoothctl disconnect timed out for %s", address)
        except Exception as e:
            logger.error("Disconnect failed: %s", e)

    def _toggle_window(self):
        if hasattr(self._window, "toggle_presentation"):
            self._window.toggle_presentation()
            return
        if self._window.isVisible():
            self._window.hide()
        else:
            self._window.show()
            self._window.raise_()
            self._window.activateWindow()
            self._tray.clear_missed_calls()
            self._window.clear_missed_calls()
            self._state.set("missed_calls", 0)

    def _refresh_devices(self):
        # Run D-Bus device enumeration in a thread — doing it on the Qt main
        # thread blocks the UI while BlueZ responds.
        if not self._hfp:
            return
        threading.Thread(target=self._refresh_devices_thread, daemon=True).start()

    STARTUP_CONNECT_S = 6.0

    def _connect_at_startup(self):
        """Timer thread: if no phone connected by itself, auto-reconnect to the
        phone used last (if it is still paired)."""
        if self._current_device_path or self._manual_disconnect or not self._hfp:
            return
        try:
            paired = {d["path"] for d in self._hfp.get_paired_devices()}
        except Exception as e:
            logger.debug("Startup connect: could not list devices: %s", e)
            return
        known = [d for d in self._cfg.bluetooth.known_devices if d.get("path") in paired]
        if not known:
            return
        last = known[-1]
        logger.info("No phone connected at startup — connecting to %s", last.get("name") or "the last phone")
        self._schedule_reconnect(last["path"], 0.1)

    def _refresh_devices_thread(self):
        try:
            live = self._hfp.get_paired_devices()
            live_paths = {d["path"] for d in live}
            # Append known-but-offline devices so the user can still select them
            offline = [
                {**d, "offline": True}
                for d in self._cfg.bluetooth.known_devices
                if d["path"] not in live_paths
            ]
            self._bridge.sig_devices_ready.emit(live + offline)
        except Exception as e:
            logger.debug("Device refresh error: %s", e)

    def _get_adapter_address(self) -> str:
        """Return the local Bluetooth adapter MAC address (e.g. 'F8:3D:C6:88:41:9B')."""
        try:
            import dbus
            bus = getattr(self._hfp, "_bus", None)
            if bus is None:
                return ""
            adapter_path = f"/org/bluez/{self._cfg.bluetooth.adapter}"
            props = dbus.Interface(
                bus.get_object("org.bluez", adapter_path),
                "org.freedesktop.DBus.Properties",
            )
            return str(props.Get("org.bluez.Adapter1", "Address"))
        except Exception as e:
            logger.debug("Could not read adapter address: %s", e)
            return ""

    def _on_quit(self):
        if self._reconnect_timer:
            self._reconnect_timer.cancel()
        if hasattr(self, "_voip"):
            self._voip.stop()
        if hasattr(self, "_hfp") and self._hfp:
            self._hfp.stop()
        self._store.close()
        self._qt_app.quit()

    # ── PBAP sync (runs in its own thread) ────────────────────────────────────

    def _pbap_sync_thread(self, device_path: str):
        """Pull contacts from phone and upsert into local DB."""
        if not self._pbap_lock.acquire(blocking=False):
            logger.debug("PBAP sync already in progress — skipping")
            return
        try:
            self._bridge.sig_sync_started.emit()
            # Allow HFP SLC to settle before PBAP starts
            time.sleep(2)

            address = ""
            if self._hfp:
                for d in self._hfp.get_paired_devices():
                    if d["path"] == device_path:
                        address = d["address"]
                        break
            if not address:
                logger.warning("PBAP sync: could not find address for %s", device_path)
                return

            from bluetooth.pbap_client import PBAPClient, PBAPUnauthorizedError, PBAPPullError

            MAX_ATTEMPTS = 3
            last_error: str = ""

            for attempt in range(1, MAX_ATTEMPTS + 1):
                if self._state.in_call:
                    self._sync_paused_for_call()
                    return
                client = PBAPClient()
                self._pbap_client = client
                try:
                    # ── Connect ───────────────────────────────────────────
                    try:
                        connected = client.connect(address)
                    except PBAPUnauthorizedError:
                        self._bridge.sig_sync_error.emit(
                            "Your phone denied contact access.\n\n"
                            "• iPhone: Settings → Bluetooth → tap ⓘ next to your computer → enable Sync Contacts\n"
                            "• Android: accept the contacts permission popup on your phone"
                        )
                        return  # Auth failure — no point retrying

                    if not connected or not client._session_path:
                        last_error = "Could not create PBAP session"
                        logger.warning("PBAP attempt %d/%d: %s", attempt, MAX_ATTEMPTS, last_error)
                        continue

                    # ── Contacts ──────────────────────────────────────────
                    try:
                        contacts = client.pull_all_contacts()
                    except PBAPUnauthorizedError:
                        self._bridge.sig_sync_error.emit(
                            "Your phone denied contact access.\n\n"
                            "• iPhone: Settings → Bluetooth → tap ⓘ next to your computer → enable Sync Contacts\n"
                            "• Android: accept the contacts permission popup on your phone"
                        )
                        return
                    except PBAPPullError as e:
                        last_error = str(e)
                        logger.warning("PBAP attempt %d/%d failed: %s", attempt, MAX_ATTEMPTS, e)
                        continue

                    if client.cancelled:
                        self._sync_paused_for_call()
                        return
                    # A pull with no pictures at all (while we have some) is more
                    # likely a phone/obexd hiccup than every picture removed:
                    # keep the saved ones rather than clearing them.
                    keep = (not any(c.photo_data for c in contacts)
                            and self._store.has_phone_photos())
                    if keep:
                        logger.warning("PBAP: no contact pictures in this sync; keeping saved ones")
                    count = 0
                    for c in contacts:
                        self._store.upsert_contact(c, keep_photo=keep)
                        count += 1
                    logger.info("PBAP: synced %d contacts", count)

                    # ── Call history ───────────────────────────────────────
                    try:
                        call_entries = client.pull_call_logs()
                        new_calls = sum(1 for e in call_entries if self._store.upsert_call_log(e))
                        if new_calls:
                            logger.info("PBAP: imported %d new call log entries", new_calls)
                    except Exception as e:
                        if not client.cancelled:
                            logger.warning("PBAP: call log sync failed (non-fatal): %s", e)

                    self._last_sync_time = time.monotonic()
                    self._bridge.sig_sync_done.emit(count)
                    return  # ── success ──

                except Exception as e:
                    if client.cancelled:
                        self._sync_paused_for_call()
                        return
                    last_error = str(e)
                    logger.warning("PBAP attempt %d/%d unexpected error: %s", attempt, MAX_ATTEMPTS, e)
                finally:
                    client.disconnect()
                    self._pbap_client = None
                if client.cancelled:
                    self._sync_paused_for_call()
                    return

                if attempt < MAX_ATTEMPTS:
                    time.sleep(3 * attempt)  # 3s, 6s backoff

            # All attempts exhausted
            logger.error("PBAP sync failed after %d attempts: %s", MAX_ATTEMPTS, last_error)
            self._bridge.sig_sync_error.emit(
                "Could not sync contacts after 3 attempts.\n\n"
                "• iPhone: Settings → Bluetooth → tap ⓘ next to your computer → enable Sync Contacts\n"
                "• Android: accept the contacts permission popup on your phone\n\n"
                f"Error: {last_error}"
            )
        finally:
            self._pbap_lock.release()