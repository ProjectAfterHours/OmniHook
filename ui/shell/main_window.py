"""
ShellWindow — the new HandsFree main window.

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

from core.services import desktop
from core.services.contacts import ContactService
from core.state import AppState, CallPhase, Connection
from ui.design.theme import ThemeManager, normalise_mode
from ui.shell import incoming
from ui.shell.call_view import CallView
from ui.shell.context import ShellContext
from ui.shell.notify import DesktopNotifier
from ui.shell.pages.contacts import ContactsPage
from ui.shell.pages.diagnostics import DiagnosticsPage, QtLogHandler
from ui.shell.pages.dialer import DialerPage
from ui.shell.pages.favorites import FavoritesPage
from ui.shell.pages.recents import RecentsPage
from ui.shell.pages.settings import SettingsPage
from ui.shell.sidebar import NAV, NAV_BOTTOM, Sidebar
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

    def __init__(self, store, state: AppState, cfg, parent=None):
        super().__init__(parent)
        self.state = state
        self.cfg = cfg
        self.setObjectName("Shell")
        self.setWindowTitle("HandsFree")
        QGuiApplication.setDesktopFileName(desktop.APP_ID)
        if _ICON.exists():
            self.setWindowIcon(QIcon(str(_ICON)))
        self.setMinimumSize(560, 480)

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

        self.ctx = ShellContext(state=state, contacts=ContactService(store, state), cfg=cfg,
                                dial=self._dial, command=self.command)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.sidebar = Sidebar(state)
        self.sidebar.navigate.connect(self.navigate)
        self.sidebar.connect_clicked.connect(self._connect_preferred)
        self.sidebar.return_to_call.connect(lambda: self._show_call(True))
        root.addWidget(self.sidebar)

        self.stack = QStackedWidget()
        self.stack.setObjectName("Pages")
        root.addWidget(self.stack, 1)
        self.pages = {
            "contacts": ContactsPage(self.ctx),
            "favorites": FavoritesPage(self.ctx),
            "recents": RecentsPage(self.ctx),
            "dialer": DialerPage(self.ctx),
            "settings": SettingsPage(self.ctx),
            "diagnostics": DiagnosticsPage(self.ctx, self.log_handler),
        }
        for p in self.pages.values():
            self.stack.addWidget(p)
        self.call_view = CallView(self.ctx)
        self.stack.addWidget(self.call_view)
        self._page = "contacts"
        self._opened_for_call = False
        self._end_timer = QTimer(self, singleShot=True, interval=1500)
        self._end_timer.timeout.connect(self._after_call)

        self._shortcuts()
        state.changed.connect(self._on_state)
        incoming.set_host(self)

        settings = QSettings("HandsFree", "HandsFree")
        geo = settings.value("shell/geometry")
        if isinstance(geo, QByteArray) and not geo.isEmpty():
            self.restoreGeometry(geo)
        else:
            self.resize(1000, 680)
        self.navigate(settings.value("shell/page", "contacts") or "contacts")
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
        elif name == "navigate":
            self.navigate(args[0])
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

    def _connect_preferred(self):
        devs = self.state.devices
        if not devs:
            self.navigate("settings")
            return
        live = [d for d in devs if not d.get("offline")]
        self.connect_requested.emit((live or devs)[0]["path"])

    # ── Navigation ───────────────────────────────────────────────────────────
    def navigate(self, key: str):
        if key not in self.pages:
            key = "contacts"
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

    def present_call(self, force: bool = False):
        """Bring the call screen up (window shown if it was hidden)."""
        self._end_timer.stop()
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
            else:
                if self.stack.currentWidget() is not self.call_view and phase != CallPhase.INCOMING:
                    self.present_call()
                if phase == CallPhase.ACTIVE:
                    self._update_call_notification()
        elif name == "muted" and st.call.phase == CallPhase.ACTIVE:
            self._update_call_notification()
        elif name == "missed_calls" and st.missed_calls:
            self._notify_missed()

    def _who(self) -> str:
        c = self.state.call
        return c.name or self.ctx.fmt(c.number) or "Unknown caller"

    def _update_call_notification(self):
        if not self.notifier.available or self.isActiveWindow():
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
        if nid == self._call_nid:
            if key == "hangup":
                self.hangup_requested.emit()
            elif key in ("mute", "unmute"):
                self.mute_requested.emit(key == "mute")
            elif key == "default":
                self.present_call(force=True)
        elif nid == self._missed_nid:
            if key == "callback" and self._missed_number:
                self.dial_requested.emit(self._missed_number)
            elif key == "default":
                self.show_and_raise()
                self.navigate("recents")

    def show_and_raise(self):
        self.show()
        self.raise_()
        self.activateWindow()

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
        sc("Ctrl+E", lambda: self.state.in_call and self.hangup_requested.emit())
        sc("Ctrl+Q", self.quit_requested.emit)
        self._call_keys = []
        for seq, fn in (("M", self.call_view.toggle_mute), ("K", self.call_view.toggle_keypad)):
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

    def closeEvent(self, e):
        s = QSettings("HandsFree", "HandsFree")
        s.setValue("shell/geometry", self.saveGeometry())
        s.setValue("shell/page", self._page)
        if QSystemTrayIcon.isSystemTrayAvailable():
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
