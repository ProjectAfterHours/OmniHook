"""Phone details: opened from the phone card in the sidebar.

Everything shown comes from AppState (HFP indicators and the handshake); no
extra Bluetooth polling. Values the phone doesn't report are "Unknown".
"""
from __future__ import annotations

import time

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QPushButton, QScrollArea, QVBoxLayout, QWidget

from core.services.contacts import last_synced
from core.state import Connection
from ui.shell.components.controls import voice_quality
from ui.shell.context import ShellContext
from ui.shell.pages.diagnostics import KeyValueCard
from ui.shell.widgets import Card, PageHeader, StatusDot, clear_layout, label, page_layout

UNKNOWN = "Unknown"


def address_of(path: str) -> str:
    tail = (path or "").rsplit("/", 1)[-1]
    return tail.replace("dev_", "").replace("_", ":") if tail.startswith("dev_") else ""


def ago(ts) -> str:
    if not ts:
        return "Never"
    d = max(0, int(time.time() - ts))
    if d < 60:
        return "Just now"
    if d < 3600:
        return f"{d // 60} min ago"
    if d < 86400:
        return f"{d // 3600} h ago"
    return time.strftime("%-d %b %Y, %H:%M", time.localtime(ts))


class DevicePage(QWidget):
    def __init__(self, ctx: ShellContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        v = page_layout(self)
        v.addWidget(PageHeader("Phone"))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        body.setObjectName("Page")
        self._col = QVBoxLayout(body)
        self._col.setContentsMargins(0, 0, 8, 0)
        self._col.setSpacing(16)
        scroll.setWidget(body)
        v.addWidget(scroll, 1)

        # Actions
        top = Card()
        h = QHBoxLayout()
        h.setSpacing(10)
        self.dot = StatusDot()
        self.headline = label("", "title")
        self.subline = label("", "muted")
        txt = QVBoxLayout()
        txt.setSpacing(2)
        txt.addWidget(self.headline)
        txt.addWidget(self.subline)
        h.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignTop)
        h.addLayout(txt, 1)
        self.reconnect = QPushButton("Reconnect")
        self.reconnect.setToolTip("Drop the Bluetooth link and connect again")
        self.reconnect.clicked.connect(lambda: ctx.command("reconnect"))
        self.disconnect = QPushButton("Disconnect")
        self.disconnect.clicked.connect(lambda: ctx.command("disconnect"))
        h.addWidget(self.reconnect)
        h.addWidget(self.disconnect)
        top.body.addLayout(h)
        self._col.addWidget(top)

        self.conn = KeyValueCard("Connection", ["Phone", "Bluetooth address", "Profile",
                                                "HD voice", "Call hold", "Three-way calling"])
        self.status = KeyValueCard("Phone status", ["Signal", "Battery", "Charging",
                                                    "Network", "Roaming"])
        self.audio = KeyValueCard("Call audio", ["Voice quality", "Codec", "Sample rate"])
        self.sync = KeyValueCard("Contacts", ["Status", "Contacts", "Last sync"])
        self._sync_btn = QPushButton("Sync now")
        self._sync_btn.clicked.connect(lambda: ctx.command("sync"))
        self.sync.body.insertWidget(self.sync.body.count() - 1, self._sync_btn, 0,
                                    Qt.AlignmentFlag.AlignLeft)
        row = QHBoxLayout()
        row.setSpacing(16)
        row.addWidget(self.conn, 1)
        row.addWidget(self.status, 1)
        self._col.addLayout(row)
        row2 = QHBoxLayout()
        row2.setSpacing(16)
        row2.addWidget(self.audio, 1)
        row2.addWidget(self.sync, 1)
        self._col.addLayout(row2)

        self.devices = Card("Phones", "Paired phones HandsFree can use. Pair new phones in "
                                      "GNOME Settings › Bluetooth.")
        self._dev_rows = QVBoxLayout()
        self._dev_rows.setSpacing(6)
        self.devices.body.addLayout(self._dev_rows)
        self._col.addWidget(self.devices)
        self._col.addStretch(1)

        ctx.state.changed.connect(self._on_state)
        ctx.state.contacts_changed.connect(self.refresh)
        self.refresh()

    def _on_state(self, name):
        if name in ("connection", "device_name", "device_path", "devices", "phone", "features",
                    "audio_link", "codec", "call", "sync"):
            self.refresh()

    def refresh(self):
        st = self.ctx.state
        c = st.connection
        on = c == Connection.CONNECTED
        name = st.device_name or (st.devices[0].get("name") if st.devices else "") or "No phone"
        self.headline.setText(name)
        self.dot.set_role({Connection.CONNECTED: "success", Connection.CONNECTING: "warning",
                           Connection.BT_OFF: "danger"}.get(c, "text_muted"))
        self.subline.setText({Connection.CONNECTED: "Connected for calls",
                              Connection.CONNECTING: "Connecting…",
                              Connection.BT_OFF: "Bluetooth is off",
                              Connection.DISCONNECTED: "Not connected"}[c]
                             + (" · on a call" if st.in_call else ""))
        self.reconnect.setText("Reconnect" if on else "Connect")
        self.reconnect.setEnabled(bool(st.devices) and c not in (Connection.CONNECTING, Connection.BT_OFF)
                                  and not st.in_call)
        self.reconnect.setToolTip("Not available during a call" if st.in_call else
                                  ("Drop the Bluetooth link and connect again" if on else "Connect to your phone"))
        self.disconnect.setEnabled(on)

        f = st.features
        yn = lambda b: (UNKNOWN if not f.known else ("Supported" if b else "Not supported"))
        addr = address_of(st.device_path) or next(
            (d.get("address", "") for d in st.devices if d.get("path") == st.device_path), "")
        self.conn.set("Phone", name if on else "Not connected")
        self.conn.set("Bluetooth address", addr or UNKNOWN)
        self.conn.set("Profile", "Hands-Free (HFP): connected" if on else "Hands-Free (HFP): not connected")
        self.conn.set("HD voice", yn(f.hd_voice) + (" (mSBC wideband)" if f.known and f.hd_voice else ""))
        self.conn.set("Call hold", yn(f.hold))
        self.conn.set("Three-way calling", yn(f.three_way))

        ph = st.phone
        dash = lambda v, fmt: UNKNOWN if (not on or v is None) else fmt(v)
        self.status.set("Signal", dash(ph.signal, lambda s: f"{s} of 5 bars"))
        self.status.set("Battery", dash(ph.battery, lambda b: f"About {b * 20}% ({b} of 5)"))
        self.status.set("Charging", dash(ph.charging, lambda b: "Yes" if b else "No"))
        self.status.set("Network", dash(ph.service, lambda s: "Available" if s else "No service"))
        self.status.set("Roaming", dash(ph.roaming, lambda r: "Yes" if r else "No"))

        link = st.audio_link or {}
        quality, detail = voice_quality(st)
        live = st.in_call and link.get("running")
        self.audio.set("Voice quality", (f"{quality} · {detail}" if live else
                                         (quality or UNKNOWN) + " (not on a call)"))
        self.audio.set("Codec", link.get("codec") if live else "Only known during a call")
        self.audio.set("Sample rate", f"{int(link.get('sample_rate', 0)) // 1000} kHz" if live
                       else "Only known during a call")

        s = st.sync
        contacts = self.ctx.contacts.all()
        when = s.last_done or last_synced(contacts)
        self.sync.set("Status", "Syncing…" if s.running else
                      (f"Last sync failed: {s.last_error}" if s.last_error else "Up to date" if when else "Not synced yet"))
        self.sync.set("Contacts", str(len(contacts)))
        self.sync.set("Last sync", ago(when))
        self._sync_btn.setEnabled(on and not s.running)

        clear_layout(self._dev_rows)
        if not st.devices:
            self._dev_rows.addWidget(label("No paired phones found", "muted"))
        for d in st.devices:
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            current = d.get("path") == st.device_path and on
            dot = StatusDot()
            dot.set_role("success" if current else ("text_muted" if d.get("offline") else "warning"))
            h.addWidget(dot)
            t = label(d.get("name") or d.get("address", ""), "")
            h.addWidget(t, 1)
            h.addWidget(label("Connected" if current else ("Not nearby" if d.get("offline") else "Available"),
                              "caption"))
            if not current:
                b = QPushButton("Connect")
                b.setEnabled(c != Connection.BT_OFF and not st.in_call)
                b.clicked.connect(lambda _=False, p=d.get("path"): self.ctx.command("connect", p))
                h.addWidget(b)
            self._dev_rows.addWidget(row)
