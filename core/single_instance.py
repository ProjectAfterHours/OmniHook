"""One OmniHook per user session (a second Bluetooth stack would conflict)."""
from __future__ import annotations

import os

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtNetwork import QLocalServer, QLocalSocket


class SingleInstance(QObject):
    message = pyqtSignal(str)

    def __init__(self, name: str = "", parent=None):
        super().__init__(parent)
        self.name = name or f"handsfree-{os.getuid()}"
        self._server = None

    def acquire(self) -> bool:
        """True if we are the first instance (and now listen for others)."""
        probe = QLocalSocket()
        probe.connectToServer(self.name)
        if probe.waitForConnected(300):
            probe.disconnectFromServer()
            return False
        QLocalServer.removeServer(self.name)       # stale socket from a crash
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._on_conn)
        return self._server.listen(self.name)

    def send(self, msg: str) -> bool:
        s = QLocalSocket()
        s.connectToServer(self.name)
        if not s.waitForConnected(1000):
            return False
        s.write(msg.encode())
        s.flush()
        s.waitForBytesWritten(1000)
        s.disconnectFromServer()
        return True

    def _on_conn(self):
        while self._server.hasPendingConnections():
            c = self._server.nextPendingConnection()
            c.readyRead.connect(lambda c=c: self.message.emit(bytes(c.readAll()).decode(errors="ignore").strip()))
            c.disconnected.connect(c.deleteLater)


# A launch from GNOME (Wayland) carries a one-time permission to bring a
# window to the front: XDG_ACTIVATION_TOKEN. When OmniHook is already running,
# the new launch passes it on; the running copy puts it in its environment,
# where Qt uses it on the next activateWindow(). Without it GNOME keeps the
# launch's spinner going and won't raise the running window.
TOKEN_VAR = "XDG_ACTIVATION_TOKEN"


def show_message(environ=None) -> str:
    token = (environ if environ is not None else os.environ).get(TOKEN_VAR, "").strip()
    return f"show {token}" if token and " " not in token else "show"


def take_show(msg: str, environ=None) -> bool:
    """True for a "show" message; stores a token it carries for Qt to use."""
    parts = msg.split()
    if not parts or parts[0] != "show":
        return False
    if len(parts) == 2:
        (environ if environ is not None else os.environ)[TOKEN_VAR] = parts[1]
    return True
