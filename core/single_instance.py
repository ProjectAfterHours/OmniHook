"""One HandsFree per user session (a second Bluetooth stack would conflict)."""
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
