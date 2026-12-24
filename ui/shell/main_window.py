"""
ShellWindow — the new OmniHook main window.

Presentation only: it renders AppState and turns user intent into the same
signals the classic MainWindow emits, so HandsFreeApp drives both alike.
The classic window's imperative methods (on_connected, on_call_active, …)
exist here as thin adapters because the controller still calls them.
"""
from __future__ import annotations

import logging
from pathlib import Path

from PyQt6.QtCore import QByteArray, QSettings, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QGuiApplication, QIcon, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QApplication, QHBoxLayout, QLineEdit, QStackedWidget, QSystemTrayIcon, QWidget,
)

from core.services import audio_devices as ad
from core.services import desktop
from core.services.contacts import ContactService
from core.services.suggest import SuggestionIndex
from core.state import AppState, CallPhase, Connection
from core.version import __version__
from ui.design.theme import ThemeManager, normalise_mode
from ui.shell import incoming
from ui.shell.call_view import CallView
from ui.shell.context import ShellContext
from ui.shell.notify import DesktopNotifier
from ui.shell.compact import CompactWindow
from ui.shell.pages.contacts import ContactsPage
from ui.shell.pages.device import DevicePage
from ui.shell.pages.diagnostics import DiagnosticsPage, QtLogHandler
from ui.shell.pages.dialer import DialerPage
from ui.shell.pages.favorites import FavoritesPage
from ui.shell.pages.messages import MessagesPage
from ui.shell.pages.recents import RecentsPage
from ui.shell.pages.settings import SettingsPage
from ui.shell.pages.setup import SetupPage
from ui.shell.pages.phone_screen import PhoneScreenPage
from ui.shell.sidebar import NAV, NAV_BOTTOM, Sidebar, SidebarEdge
from ui.shell.widgets import retheme_tree, set_palette

logger = logging.getLogger(__name__)

COMPACT_W = 760
_ICON = Path(__file__).resolve().parents[2] / "resources" / "icon.svg"


class ShellWindow(QWidget):
    # ── Same outgoing signals as the classic MainWindow ──
    dial_requested = pyqtSignal(str)
    sync_requested = pyqtSignal()
    connect_requested = pyqtSignal(str)
    disconnect_requested = pyqtSignal()
    bt_power_on_requested = pyqtSignal()
    bt_power_off_requested = pyqtSignal()
    setup_action_requested = pyqtSignal(str)   # set-up check: fix_calls | power_on | …
    audio_output_changed = pyqtSignal(str)
    audio_input_changed = pyqtSignal(str)
    volume_changed = pyqtSignal(int)
    ring_volume_changed = pyqtSignal(int)
    mic_sensitivity_changed = pyqtSignal(int)
    theme_changed = pyqtSignal(str)
    hangup_requested = pyqtSignal()
    mute_requested = pyqtSignal(bool)
    dtmf_requested = pyqtSignal(str)
    mute_btn_clicked = pyqtSignal()
    # ── New ──
    answer_requested = pyqtSignal()
    decline_requested = pyqtSignal()
    region_changed = pyqtSignal(str)
    echo_cancel_changed = pyqtSignal(bool)
    ui_option_changed = pyqtSignal(str, object)
    quit_requested = pyqtSignal()
    hold_requested = pyqtSignal()
    call_op_requested = pyqtSignal(str)        # telephony operation key
    add_call_requested = pyqtSignal(str)       # number
    send_extension_requested = pyqtSignal()
    reconnect_requested = pyqtSignal()
    WATCH_AUDIO = True
    CHECK_UPDATES = True
    ASK_AFTER_GOING_BACK = True
    WATCH_INSTALLED = True
    WATCH_CHARGING = True                    # asks GitHub at start and daily; tests turn it off
    ENABLE_INTELLIGENCE = True              # tests turn the pactl watcher off
    START_PAGES = ("recents", "contacts", "favorites", "dialer", "messages", "last")

    def _gpu_from_start(self):
        """With Messages set up, draw this window with the GPU from the start:
        otherwise Qt rebuilds the whole window when Messages' web view first
        appears, and it blinks. A hidden 1-pixel GPU widget does that for this
        window only; menus and other pop-ups keep the normal drawing (forcing
        the GPU for every window made menus show a blown-up first frame)."""
        from PyQt6.QtGui import QGuiApplication as _QGA
        if _QGA.platformName() in ("offscreen", "minimal"):
            return
        try:
            from core.config import load_pref
            if not load_pref("messages_enabled", False):
                return
            from PyQt6.QtOpenGLWidgets import QOpenGLWidget
            self._gpu_anchor = QOpenGLWidget(self)
            self._gpu_anchor.setFixedSize(1, 1)
            self._gpu_anchor.hide()
        except Exception as e:
            logger.debug("GPU drawing not set up: %s", e)

    def __init__(self, store, state: AppState, cfg, parent=None):
        super().__init__(parent)
        self.state = state
        self.cfg = cfg
        self.setObjectName("Shell")
        self.setWindowTitle("OmniHook")
        QGuiApplication.setDesktopFileName(desktop.APP_ID)
        if _ICON.exists():
            self.setWindowIcon(QIcon(str(_ICON)))
        self.setMinimumSize(560, 480)
        self._gpu_from_start()

        # Theme
        mode = cfg.ui.theme_mode or normalise_mode(cfg.ui.theme)
        self.theme = ThemeManager(mode)
        self.theme.changed.connect(self._on_theme)

        # Logging into Diagnostics
        self.log_handler = QtLogHandler()
        logging.getLogger().addHandler(self.log_handler)

        self.notifier = DesktopNotifier()
        self.notifier.action.connect(self._on_notification_action)
        self._call_nid = 0
        self._missed_nid = 0
        self._missed_number = ""

        contacts = ContactService(store, state)
        self.suggestions = SuggestionIndex(contacts.all, lambda: contacts.recent_calls(500),
                                           state.region)
        state.contacts_changed.connect(self.suggestions.invalidate)
        state.calls_changed.connect(self.suggestions.invalidate)
        self.audio_devices = ad.DeviceWatcher(self, start=self.WATCH_AUDIO)
        self.intelligence = None
        if self.ENABLE_INTELLIGENCE and hasattr(cfg, "intelligence"):
            try:
                from intelligence.engine import IntelligenceEngine
                self.intelligence = IntelligenceEngine(contacts, state, cfg, parent=self)
            except Exception:
                logging.getLogger(__name__).exception("Call intelligence unavailable")
        from core.services.update_check import UpdateCheck
        self.updates = UpdateCheck(self)
        self.updates.available.connect(self._announce_update)
        self._update_nid = 0
        self._went_back_nid = 0
        self._went_back_from = ""
        if self.ASK_AFTER_GOING_BACK:          # even with automatic checks off
            QTimer.singleShot(6_000, self.ask_after_going_back)
        if self.CHECK_UPDATES:
            QTimer.singleShot(20_000, self.updates.check_on_start)
            self._update_timer = QTimer(self, interval=6 * 3600 * 1000)
            self._update_timer.timeout.connect(self.updates.check_if_due)
            self._update_timer.start()
        # Updated underneath (Software Updater doesn't restart apps): say so
        # once, never during a call, with a Restart button.
        self._installed_nid = 0
        self._installed_told = ""
        self._installed_timer = QTimer(self, interval=60_000)
        self._installed_timer.timeout.connect(self.check_installed)
        if self.WATCH_INSTALLED:
            self._installed_timer.start()
        # Charging: Bluetooth only gives the battery level; adb (Phone
        # screen's connection, USB or Wi-Fi) says whether it's on a charger.
        self._charging_timer = QTimer(self, interval=5 * 60_000)   # safety net only
        self._charging_timer.timeout.connect(self.check_charging)
        self.ctx = ShellContext(state=state, contacts=contacts, cfg=cfg,
                                dial=self._dial, command=self.command,
                                suggestions=self.suggestions, audio_devices=self.audio_devices,
                                intelligence=self.intelligence, updates=self.updates)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.sidebar = Sidebar(state)
        self.sidebar.navigate.connect(self.navigate)
        self.sidebar.connect_clicked.connect(self._connect_preferred)
        self.sidebar.details_clicked.connect(lambda: self.navigate("device"))
        self.sidebar.return_to_call.connect(lambda: self._show_call(True))
        self.sidebar.set_dragged_width(cfg.ui.sidebar_width)
        root.addWidget(self.sidebar)
        self.sidebar_edge = SidebarEdge(self.sidebar)
        self.sidebar_edge.resized.connect(lambda w: self.ui_option_changed.emit("sidebar_width", w))
        root.addWidget(self.sidebar_edge)

        self.stack = QStackedWidget()
        self.stack.setObjectName("Pages")
        root.addWidget(self.stack, 1)
        self.pages = {
            "contacts": ContactsPage(self.ctx),
            "favorites": FavoritesPage(self.ctx),
            "recents": RecentsPage(self.ctx),
            "dialer": DialerPage(self.ctx),
            "messages": MessagesPage(self.ctx, self),
            "settings": SettingsPage(self.ctx),
            "diagnostics": DiagnosticsPage(self.ctx, self.log_handler),
            "device": DevicePage(self.ctx),
            "setup": SetupPage(self.ctx),
            "phone_screen": PhoneScreenPage(self.ctx),
        }
        for p in self.pages.values():
            self.stack.addWidget(p)
        self.call_view = CallView(self.ctx)
        self.stack.addWidget(self.call_view)
        self._page = "recents"
        self._opened_for_call = False
        self.compact = CompactWindow(self.ctx)
        self.compact.expand_requested.connect(self.show_full)
        self.compact.closed.connect(self._on_compact_closed)
        self.mode = "full"                 # full | compact (which window is in use)
        self._mode_before_call = None
        self._setup_announced = False
        self._setup_nid = 0
        self._end_timer = QTimer(self, singleShot=True, interval=1500)
        self._end_timer.timeout.connect(self._after_call)

        self._shortcuts()
        state.changed.connect(self._on_state)
        self.start_charging_watch()
        state.changed.connect(lambda name: name == "calls" and self.WATCH_INSTALLED
                              and self.check_installed())
        incoming.set_host(self)

        settings = QSettings("OmniHook", "OmniHook")
        geo = settings.value("shell/geometry")
        if isinstance(geo, QByteArray) and not geo.isEmpty():
            self.restoreGeometry(geo)
        else:
            self.resize(1000, 680)
        start = cfg.ui.start_page if cfg.ui.start_page in self.START_PAGES else "recents"
        if start == "last":
            start = settings.value("shell/page", "recents") or "recents"
        self.navigate(start)
        self.theme.apply()

    # ── Commands from pages ──────────────────────────────────────────────────
    def _dial(self, number: str):
        if number:
            self.dial_requested.emit(number)

    def command(self, name: str, *args):
        st = self.state
        simple = {
            "sync": self.sync_requested, "disconnect": self.disconnect_requested,
            "hangup": self.hangup_requested, "answer": self.answer_requested,
            "decline": self.decline_requested,
        }
        if name in simple:
            simple[name].emit()
        elif name == "connect":
            self.connect_requested.emit(args[0])
        elif name == "bt_power":
            (self.bt_power_on_requested if args[0] else self.bt_power_off_requested).emit()
        elif name == "audio_output":
            self.audio_output_changed.emit(args[0] or "")
        elif name == "audio_input":
            self.audio_input_changed.emit(args[0] or "")
        elif name == "volume":
            self.volume_changed.emit(int(args[0]))
        elif name == "ring_volume":
            self.ring_volume_changed.emit(int(args[0]))
        elif name == "mic_sensitivity":
            self.mic_sensitivity_changed.emit(int(args[0]))
        elif name == "mute":
            self.mute_requested.emit(bool(args[0]))
        elif name == "dtmf":
            self.dtmf_requested.emit(args[0])
        elif name == "region":
            self.region_changed.emit(args[0])
        elif name == "echo_cancel":
            self.echo_cancel_changed.emit(bool(args[0]))
        elif name == "notifications_muted":
            if bool(args[0]) != st.notifications_muted:
                self.mute_btn_clicked.emit()
        elif name == "theme_mode":
            self.theme.set_mode(args[0])
            self.ui_option_changed.emit("theme_mode", args[0])
        elif name == "get_theme_mode":
            return self.theme.mode
        elif name == "autostart":
            try:
                desktop.set_autostart(bool(args[0]))
            except OSError as e:
                logger.warning("Could not change autostart: %s", e)
        elif name == "start_minimised":
            self.ui_option_changed.emit("start_minimised", bool(args[0]))
        elif name == "open_latest_message":
            self.pages["messages"].open_latest()
        elif name == "navigate":
            if self.mode == "compact" and self.compact.isVisible():
                self.show_full()
            self.navigate(args[0])
        elif name == "hold":
            self.hold_requested.emit()
        elif name == "call_op":
            self.call_op_requested.emit(args[0])
        elif name == "add_call":
            self.add_call_requested.emit(args[0])
        elif name == "send_extension":
            self.send_extension_requested.emit()
        elif name == "reconnect":
            self.reconnect_requested.emit()
        elif name == "setup_action":
            self.setup_action_requested.emit(args[0])
        elif name == "redial":
            number = self.redial_number()
            if number:
                self.dial_requested.emit(number)
        elif name == "compact":
            self.show_compact()
        elif name == "full":
            self.show_full()
        elif name == "intelligence_option":
            # The engine already applied it; persist via the controller.
            self.ui_option_changed.emit(f"intelligence.{args[0]}", bool(args[1]))
        elif name in ("start_page", "start_mode", "close_to_tray", "compact_on_call",
                      "compact_on_top"):
            setattr(self.cfg.ui, name, args[0])
            if name == "compact_on_top":
                self.compact.set_keep_above(bool(args[0]))
            self.ui_option_changed.emit(name, args[0])
        elif name == "open_contact":
            self.navigate("contacts")
            page = self.pages["contacts"]
            page.search.clear()
            page.list.set_rows(page.list.model_.rows(), keep=args[0])
        elif name == "add_contact":
            self.navigate("contacts")
            self.pages["contacts"].add_contact(args[0])
        else:
            logger.debug("Unknown UI command %s", name)
        return None

    def redial_number(self) -> str:
        if self.state.last_dialled:
            return self.state.last_dialled
        for log in self.ctx.contacts.recent_calls(50):
            if log.direction == "outgoing" and log.number:
                return log.number
        return ""

    # ── Presentation modes ───────────────────────────────────────────────────
    def start_presentation(self, mode: str | None = None):
        """Show OmniHook as configured: full window, compact window, or tray only."""
        mode = mode or self.cfg.ui.start_mode
        if mode == "compact":
            self.show_compact()
        elif mode == "tray" and QSystemTrayIcon.isSystemTrayAvailable():
            pass
        else:
            self.show_full()

    def toggle_presentation(self):
        """Tray click: hide whichever window is showing, or bring the current one back."""
        win = self.compact if self.mode == "compact" else self
        if win.isVisible() and win.isActiveWindow():
            win.hide()
        else:
            self.restore_presentation()

    def restore_presentation(self):
        if self.mode == "compact":
            self.show_compact()
        else:
            self.show_full()

    def show_compact(self):
        """Switch to the compact window. Only windows change: the phone and call are untouched."""
        self.mode = "compact"
        if self.isVisible():
            self._save_geometry()
            self.hide()
        self.bring_forward(self.compact)

    def show_full(self):
        self.mode = "full"
        if self.compact.isVisible():
            self.compact.hide()
        if self.state.in_call:
            self._end_timer.stop()
            self._show_call()
        self.show_and_raise()

    def open_home(self):
        """Tray › Open OmniHook: the window on its start page (Settings ›
        Open on), not whatever page was last shown. During a call, the call."""
        self.show_full()
        if self.state.in_call:
            return
        start = self.cfg.ui.start_page if self.cfg.ui.start_page in self.START_PAGES else "recents"
        if start != "last":
            self.navigate(start)

    def _on_compact_closed(self):
        # Closing the compact window: keep running in the tray, or come back to the full window.
        if not (self.cfg.ui.close_to_tray and QSystemTrayIcon.isSystemTrayAvailable()):
            self.show_full()

    def _connect_preferred(self):
        if self.state.setup.problems:
            self.command("navigate", "setup")
            return
        devs = self.state.devices
        if not devs:
            self.navigate("settings")
            return
        live = [d for d in devs if not d.get("offline")]
        self.connect_requested.emit((live or devs)[0]["path"])

    # ── Navigation ───────────────────────────────────────────────────────────
    def navigate(self, key: str):
        if key not in self.pages:
            key = "recents"
        self._page = key
        if self.stack.currentWidget() is self.call_view and self.state.in_call:
            self.sidebar.callbar.show()
        self.stack.setCurrentWidget(self.pages[key])
        self.sidebar.select(key)
        if key == "recents" and self.state.missed_calls:
            QTimer.singleShot(0, self.clear_missed_calls_from_ui)

    def clear_missed_calls_from_ui(self):
        self.state.set("missed_calls", 0)

    def _show_call(self, focus: bool = False):
        self.stack.setCurrentWidget(self.call_view)
        self.sidebar.select("")
        self.sidebar.callbar.hide()
        if focus:
            self.call_view.setFocus()

    def present_call(self, force: bool = False, quiet: bool = False):
        """Bring the call screen up (window shown if it was hidden).
        quiet (Do Not Disturb): switch an open window to the call screen,
        but don't open or raise one."""
        self._end_timer.stop()
        if quiet and not force:
            if self.isVisible() or self.compact.isVisible():
                self._show_call()
            return
        if self.mode == "compact":
            if not self.compact.isVisible():
                self.compact.show()
            if force:
                self.compact.raise_()
                self.compact.activateWindow()
            self._show_call()
            return
        self._show_call()
        if not self.isVisible():
            self._opened_for_call = True
            self.show()
        if force or self._opened_for_call:
            self.raise_()
            self.activateWindow()

    def _after_call(self):
        if self.state.in_call:
            return
        self.sidebar.callbar.hide()
        if self.stack.currentWidget() is self.call_view:
            self.navigate(self._page)
        if self._opened_for_call:
            self._opened_for_call = False
            self.hide()

    # ── State ────────────────────────────────────────────────────────────────
    def _on_state(self, name: str):
        st = self.state
        if name == "call":
            phase = st.call.phase
            if phase == CallPhase.IDLE:
                self.notifier.close(self._call_nid)
                self._call_nid = 0
                self._end_timer.start()
                if self._mode_before_call == "full" and self.mode == "compact":
                    QTimer.singleShot(1500, lambda: not self.state.in_call and self.show_full())
                self._mode_before_call = None
            elif self.cfg.ui.compact_on_call and self._mode_before_call is None:
                self._mode_before_call = self.mode
                if self.mode == "full" and self.isVisible():
                    self.show_compact()
            if phase == CallPhase.IDLE:
                pass
            elif self.mode == "compact" and self.compact.isVisible():
                if phase == CallPhase.ACTIVE:
                    self._update_call_notification()
            else:
                if self.stack.currentWidget() is not self.call_view and phase != CallPhase.INCOMING:
                    self.present_call()
                if phase == CallPhase.ACTIVE:
                    self._update_call_notification()
        elif name == "muted" and st.call.phase == CallPhase.ACTIVE:
            self._update_call_notification()
        elif name == "missed_calls" and st.missed_calls:
            self._notify_missed()
        elif name == "setup":
            self._on_setup()

    def _on_setup(self):
        """The first time the check finds a problem: open Set up, or say so."""
        rep = self.state.setup
        if not rep.checked or rep.busy or self._setup_announced:
            return
        settings = QSettings("OmniHook", "OmniHook")
        first_run = not settings.value("shell/setup_seen", False, type=bool)
        if (first_run and rep.ready and any(c.status == "suggest" for c in rep.checks)
                and self.isVisible()):
            # First run with everything working: show the recommendations once.
            self._setup_announced = True
            settings.setValue("shell/setup_seen", True)
            self.command("navigate", "setup")
            return
        if rep.problems and all(c.key != "calls_role" or c.status != "info" for c in rep.checks):
            self._setup_announced = True
            settings.setValue("shell/setup_seen", True)
            if self.isVisible() or (self.mode == "compact" and self.compact.isVisible()):
                self.command("navigate", "setup")
            else:
                self._setup_nid = self.notifier.notify(
                    "OmniHook needs setting up",
                    rep.problems[0].title + ". Open OmniHook to fix it.",
                    actions=[("default", "Open")])
        elif rep.ready:
            self._setup_announced = True
            settings.setValue("shell/setup_seen", True)

    def _who(self) -> str:
        c = self.state.call
        return c.name or self.ctx.fmt(c.number) or "Unknown caller"

    def _update_call_notification(self):
        if not self.notifier.available or self.isActiveWindow() or self.compact.isActiveWindow():
            return
        mute = ("unmute", "Unmute") if self.state.muted else ("mute", "Mute")
        self._call_nid = self.notifier.notify(
            f"On call — {self._who()}", "Muted" if self.state.muted else "",
            actions=[mute, ("hangup", "Hang up")], urgency=1, resident=True,
            replaces=self._call_nid, category="call.ongoing")

    def _notify_missed(self):
        if not self.notifier.available:
            return
        self._missed_number = self.state.call.number
        n = self.state.missed_calls
        title = f"Missed call — {self._who()}" if n == 1 else f"{n} missed calls"
        actions = [("callback", "Call back")] if self._missed_number and n == 1 else []
        self._missed_nid = self.notifier.notify(title, "", actions=actions, urgency=1,
                                                replaces=self._missed_nid, category="call.unanswered")

    def _on_notification_action(self, nid: int, key: str):
        if self.pages["messages"].notification_action(nid, key):
            return
        if nid == self._call_nid:
            if key == "hangup":
                self.hangup_requested.emit()
            elif key in ("mute", "unmute"):
                self.mute_requested.emit(key == "mute")
            elif key == "default":
                self.present_call(force=True)
        elif nid and nid == self._installed_nid:
            self.restart_app()
        elif nid and nid == self._went_back_nid:
            self.report_going_back()
        elif nid and nid == self._update_nid:
            rel = self.updates.newer
            from core.services.update_check import open_software_updater
            # Installed through apt: Ubuntu's Software Updater takes it from here
            if not (rel is not None and rel.apt and open_software_updater()):
                self.show_and_raise()
                self.navigate("settings")
        elif nid and nid == self._setup_nid:
            self.show_and_raise()
            self.navigate("setup")
        elif nid == self._missed_nid:
            if key == "callback" and self._missed_number:
                self.dial_requested.emit(self._missed_number)
            elif key == "default":
                self.show_and_raise()
                self.navigate("recents")

    def _announce_update(self, rel):
        """Once per new version; it waits in Settings › About."""
        from core.services.update_check import current, kind_note
        if self.notifier.available:
            if rel.apt:
                body, button = (f"You have {current()}. Install it from Software Updater.",
                                "Open Software Updater")
            else:
                body, button = f"You have {current()}. Open Settings to get it.", "Open Settings"
            body = kind_note(rel.version) + body
            self._update_nid = self.notifier.notify(
                f"OmniHook {rel.version} is available", body, actions=[("default", button)])

    def _phone_screen(self):
        page = self.pages.get("phone_screen") if hasattr(self, "pages") else None
        return getattr(page, "screen", None)

    def start_charging_watch(self):
        screen = self._phone_screen()
        if screen is None or not self.WATCH_CHARGING:
            return
        screen.charging.connect(self._on_charging)
        self.state.changed.connect(lambda name: name == "connection" and self.check_charging())
        screen.watch_charging()                 # listeners: plugged in / charger changes, at once
        from PyQt6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(screen.stop_watching)
        self._charging_timer.start()
        QTimer.singleShot(3_000, self.check_charging)

    def check_charging(self, probe: bool = True):
        """The safety net behind Phone screen's listeners (every 5 minutes, and
        when the phone connects over Bluetooth). probe: also ask adb whether the
        phone is there, in case a listener missed it."""
        screen = self._phone_screen()
        if screen is None:
            return
        if self.state.connected and screen.reachable:
            screen.read_charging()
            return
        if self.state.phone.charging is not None:
            self._on_charging(None)
        if probe and self.state.connected and not screen.is_open:
            screen.refresh()                     # in the background

    def _on_charging(self, value):
        if self.state.phone.charging != value and (self.state.connected or value is None):
            logger.info("Phone: %s", {True: "charging", False: "not charging",
                                      None: "charging unknown"}[value])
            self.state.update("phone", charging=value)

    def in_call(self) -> bool:
        return bool(getattr(self.ctx.state, "calls", ()))

    def check_installed(self):
        """Another version installed underneath: tell once (after any call)."""
        from core.services import update_check as uc
        v = uc.installed_version()
        if not v or v == self._installed_told or self.in_call():
            return
        self._installed_told = v
        logger.info("Updates: %s installed while %s runs; asking to restart", v, __version__)
        page = self.pages.get("settings")
        if page is not None and hasattr(page, "_show_updates"):
            page._show_updates()
        if self.notifier.available:
            self._installed_nid = self.notifier.notify(
                f"OmniHook {v} is installed",
                uc.kind_note(v) + "Restart OmniHook to use it.",
                actions=[("default", "Restart OmniHook")])

    def restart_app(self) -> bool:
        """Quit, then start again once this process has gone (one runs at a
        time). Never during a call: False, and nothing happens."""
        import os
        from PyQt6.QtCore import QProcess
        if self.in_call():
            logger.info("Updates: restart put off: a call is in progress")
            return False
        logger.info("Updates: restarting OmniHook")
        QProcess.startDetached("sh", ["-c", f"while kill -0 {os.getpid()} 2>/dev/null; "
                                            "do sleep 0.3; done; exec omnihook"])
        self.quit_requested.emit()
        return True

    def ask_after_going_back(self):
        """After "Go back", once: what went wrong? A report gets it fixed."""
        from core.services import update_check as uc
        v = uc.went_back_from()
        if not v or not self.notifier.available:
            return
        uc.asked_about(v)
        self._went_back_from = v
        logger.info("Updates: went back from %s; asking for a report", v)
        self._went_back_nid = self.notifier.notify(
            f"You went back from OmniHook {v}",
            "What went wrong? A problem report helps get it fixed.",
            actions=[("default", "Report a problem")])

    def report_going_back(self):
        self.show_and_raise()
        self.navigate("diagnostics")
        page = self.pages.get("diagnostics")
        if page is not None and hasattr(page, "report_problem"):
            page.report_problem(f"Went back from {self._went_back_from}")

    def show_and_raise(self):
        self.bring_forward(self)

    # Wayland doesn't let an app place its window or jump in front of others;
    # GNOME centres and focuses windows when they open. So a window that's
    # open but behind others (or minimised) is closed and opened again: it then
    # comes up centred, in front and focused. One already in front is left be.
    REOPEN_DELAY_MS = 60
    # A window shown this recently is still being focused by GNOME (not yet
    # "active"): reopening it then is just a flicker, so it's only raised.
    JUST_SHOWN_S = 1.5

    def prefill_dialer(self, number: str):
        """Put a number in the Dialer (a clicked phone link); the user presses Call."""
        if self.mode == "compact" and self.compact.isVisible():
            self.show_full()
        self.navigate("dialer")
        self.pages["dialer"].set_number(number)
        self.pages["dialer"].focus_field()

    def bring_forward(self, win):
        import time
        just_shown = time.monotonic() - getattr(win, "_shown_at", -1e9) < self.JUST_SHOWN_S
        if (win.isVisible() and not just_shown
                and (win.isMinimized() or not win.isActiveWindow())):
            win.hide()
            QTimer.singleShot(self.REOPEN_DELAY_MS, lambda: self._show_front(win))
            return
        self._show_front(win)

    @staticmethod
    def _show_front(win):
        import time
        if win.isMinimized():
            win.showNormal()
        else:
            win.show()
        win.raise_()
        win.activateWindow()
        win._shown_at = time.monotonic()

    # ── Theme / layout ───────────────────────────────────────────────────────
    def showEvent(self, e):
        super().showEvent(e)
        if not getattr(self, "_focused_once", False):
            self._focused_once = True
            page = self.pages.get(self._page)
            target = getattr(page, "search", None) or getattr(page, "field", None)
            if target is not None and self.stack.currentWidget() is page:
                QTimer.singleShot(0, target.setFocus)

    def _on_theme(self, p):
        set_palette(p)
        retheme_tree(self, p)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.sidebar.set_compact(self.width() < COMPACT_W)

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == e.Type.ActivationChange and self.isActiveWindow() and self._call_nid:
            self.notifier.close(self._call_nid)
            self._call_nid = 0
        elif e.type() == e.Type.ActivationChange and not self.isActiveWindow() \
                and self.state.call.phase == CallPhase.ACTIVE:
            QTimer.singleShot(300, self._update_call_notification)

    def _voice_dial(self):
        """Ctrl+Shift+V: open the dialer and start listening."""
        if self.state.in_call:
            return
        if self.mode == "compact" and self.compact.isVisible():
            self.compact.entry.start_voice()
            return
        self.navigate("dialer")
        self.pages["dialer"].entry.start_voice()

    def voice_dial_from_tray(self):
        """Tray "Dial by voice": bring up the window last used (compact or
        full) on its dialer and start listening. The result waits there for
        the user to confirm, as with the microphone button."""
        if self.state.in_call:
            return
        if self.mode == "compact":
            self.show_compact()
            self.compact.entry.start_voice()
        else:
            self.show_full()
            self.navigate("dialer")
            self.pages["dialer"].entry.start_voice()

    def _shortcuts(self):
        def sc(seq, fn, ctx=Qt.ShortcutContext.WindowShortcut):
            s = QShortcut(QKeySequence(seq), self)
            s.setContext(ctx)
            s.activated.connect(fn)
            return s

        for key, _t, _i, seq in NAV + NAV_BOTTOM:
            sc(seq, lambda k=key: self.navigate(k))
        sc("Ctrl+F", self._focus_search)
        sc("Ctrl+L", lambda: (self.navigate("dialer"), self.pages["dialer"].focus_field()))
        sc("Ctrl+Shift+V", self._voice_dial)
        sc("Ctrl+E", lambda: self.state.in_call and self.hangup_requested.emit())
        sc("Ctrl+Shift+M", self.show_compact)
        sc("Ctrl+Return", lambda: self.state.call.extension and self.send_extension_requested.emit())
        sc("Ctrl+Q", self.quit_requested.emit)
        self._call_keys = []
        for seq, fn in (("M", self.call_view.toggle_mute), ("K", self.call_view.toggle_keypad),
                        ("H", self.hold_requested.emit)):
            self._call_keys.append(sc(seq, fn))
        for d in "0123456789*#":
            self._call_keys.append(sc(d, lambda d=d: self.call_view.send_digit(d)))
        self._call_keys.append(sc("Return", lambda: self.state.call.phase == CallPhase.INCOMING
                                  and self.answer_requested.emit()))
        self._call_keys.append(sc("Escape", lambda: self.state.call.phase == CallPhase.INCOMING
                                  and self.decline_requested.emit()))
        self.stack.currentChanged.connect(self._sync_call_keys)
        self._sync_call_keys()

    def _sync_call_keys(self, *_):
        on = self.stack.currentWidget() is self.call_view
        for s in self._call_keys:
            s.setEnabled(on)

    def _focus_search(self):
        if self._page not in ("contacts", "recents"):
            self.navigate("contacts")
        page = self.pages[self._page]
        page.search.setFocus()
        page.search.selectAll()

    def _save_geometry(self):
        s = QSettings("OmniHook", "OmniHook")
        s.setValue("shell/geometry", self.saveGeometry())
        s.setValue("shell/page", self._page)

    def closeEvent(self, e):
        self._save_geometry()
        if self.cfg.ui.close_to_tray and QSystemTrayIcon.isSystemTrayAvailable():
            e.ignore()
            self.hide()
        else:
            e.accept()
            self.quit_requested.emit()

    # ── Adapters for the controller's classic window calls ───────────────────
    def apply_theme(self, name: str):
        if not self.cfg.ui.theme_mode:
            self.theme.set_mode(normalise_mode(name))

    def on_connecting(self, *_):
        pass

    def on_connected(self, *_):
        pass

    def on_disconnected(self, *_):
        pass

    def on_bt_powered(self, *_):
        pass

    def on_sync_started(self, *_):
        pass

    def on_sync_done(self, *_):
        pass

    def set_devices(self, *_):
        pass

    def on_dialling(self, *_):
        self.present_call()

    def on_call_active(self, *_):
        if self.stack.currentWidget() is not self.call_view:
            self.present_call()

    def on_call_ended(self):
        pass                      # state change handles the transition

    def add_missed_call(self):
        pass

    def clear_missed_calls(self):
        pass

    def set_muted(self, *_):
        pass

    def set_audio_selection(self, *_, **__):
        pass

    def refresh_call_log(self):
        self.state.calls_changed.emit()

    def refresh_contacts(self):
        self.state.contacts_changed.emit()
