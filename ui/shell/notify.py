"""GNOME/freedesktop notifications with action buttons (via QtDBus)."""
from __future__ import annotations

import logging
from typing import Optional

from PyQt6.QtCore import QMetaType, QObject, QVariant, pyqtSignal, pyqtSlot

logger = logging.getLogger(__name__)

_SVC = "org.freedesktop.Notifications"
_PATH = "/org/freedesktop/Notifications"

try:
    from PyQt6.QtDBus import QDBusArgument, QDBusConnection, QDBusInterface, QDBusMessage
    _HAVE_DBUS = True
except Exception:          # pragma: no cover - QtDBus missing
    _HAVE_DBUS = False


def _typed(value, mtype):
    a = QDBusArgument()
    a.add(value, mtype.value)
    return a


class DesktopNotifier(QObject):
    action = pyqtSignal(int, str)     # notification id, action key
    closed = pyqtSignal(int)

    def __init__(self, app_name: str = "HandsFree", icon: str = "handsfree", parent=None):
        super().__init__(parent)
        self._app, self._icon = app_name, icon
        self._iface = None
        self._caps: set[str] = set()
        if not _HAVE_DBUS:
            return
        bus = QDBusConnection.sessionBus()
        if not bus.isConnected():
            return
        self._iface = QDBusInterface(_SVC, _PATH, _SVC, bus)
        if not self._iface.isValid():
            self._iface = None
            return
        try:
            r = self._iface.call("GetCapabilities")
            self._caps = set(r.arguments()[0]) if r.arguments() else set()
        except Exception:
            pass
        bus.connect(_SVC, _PATH, _SVC, "ActionInvoked", self._on_action)
        bus.connect(_SVC, _PATH, _SVC, "NotificationClosed", self._on_closed)

    @property
    def available(self) -> bool:
        return self._iface is not None

    @property
    def supports_actions(self) -> bool:
        return "actions" in self._caps

    def notify(self, summary: str, body: str = "", actions: Optional[list[tuple[str, str]]] = None,
               urgency: int = 1, resident: bool = False, transient: bool = False,
               replaces: int = 0, timeout_ms: int = -1, category: str = "") -> int:
        if not self._iface:
            return 0
        flat: list[str] = []
        for key, text in actions or []:
            flat += [key, text]
        hints = {"urgency": QVariant(_typed(urgency, QMetaType.Type.UChar)),
                 "desktop-entry": "handsfree"}
        if resident:
            hints["resident"] = True
        if transient:
            hints["transient"] = True
        if category:
            hints["category"] = category
        try:
            r = self._iface.call("Notify", self._app, _typed(replaces, QMetaType.Type.UInt),
                                 self._icon, summary, body,
                                 _typed(flat, QMetaType.Type.QStringList), hints, timeout_ms)
            args = r.arguments()
            if r.errorMessage():
                logger.debug("Notify failed: %s", r.errorMessage())
            return int(args[0]) if args else 0
        except Exception as e:
            logger.debug("Notify failed: %s", e)
            return 0

    def close(self, nid: int):
        if self._iface and nid:
            try:
                self._iface.call("CloseNotification", _typed(nid, QMetaType.Type.UInt))
            except Exception:
                pass

    @pyqtSlot(QDBusMessage)
    def _on_action(self, msg):
        a = msg.arguments()
        if len(a) >= 2:
            self.action.emit(int(a[0]), str(a[1]))

    @pyqtSlot(QDBusMessage)
    def _on_closed(self, msg):
        a = msg.arguments()
        if a:
            self.closed.emit(int(a[0]))
