"""Diagnostics: the real negotiated audio link, phone status and a live log."""
from __future__ import annotations

import logging
import platform
import time
from collections import deque

from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtGui import QGuiApplication, QTextCursor
from PyQt6.QtWidgets import (
    QComboBox, QGridLayout, QHBoxLayout, QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout,
    QWidget,
)

from core.services import audio_devices as ad
from core.version import __version__
from ui.shell.context import ShellContext
from ui.shell.widgets import Card, PageHeader, SearchField, label, page_layout

_CODECS = {1: "CVSD (narrowband, 8 kHz)", 2: "mSBC (wideband, 16 kHz)"}


class _LogBus(QObject):
    record = pyqtSignal(int, str)


class QtLogHandler(logging.Handler):
    """Keeps the last N formatted records and forwards new ones to the UI."""

    def __init__(self, capacity: int = 3000):
        super().__init__(logging.DEBUG)
        self.bus = _LogBus()
        self.buffer: deque = deque(maxlen=capacity)
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s",
                                            "%H:%M:%S"))

    def emit(self, rec):
        try:
            text = self.format(rec)
        except Exception:
            return
        self.buffer.append((rec.levelno, text))
        try:
            self.bus.record.emit(rec.levelno, text)
        except RuntimeError:
            pass


class KeyValueCard(Card):
    def __init__(self, title: str, keys: list[str], parent=None):
        super().__init__(title, parent=parent)
        self.title = title
        g = QGridLayout()
        g.setHorizontalSpacing(24)
        g.setVerticalSpacing(8)
        g.setColumnStretch(1, 1)
        self._vals = {}
        for i, k in enumerate(keys):
            g.addWidget(label(k, "muted"), i, 0)
            v = label("—")
            v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            v.setWordWrap(True)
            g.addWidget(v, i, 1)
            self._vals[k] = v
        self.body.addLayout(g)
        self.body.addStretch(1)

    def set(self, key: str, value) -> None:
        self._vals[key].setText("—" if value in (None, "") else str(value))

    def items(self):
        return [(k, v.text()) for k, v in self._vals.items()]


class DiagnosticsPage(QWidget):
    def __init__(self, ctx: ShellContext, log_handler: QtLogHandler, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._log = log_handler
        outer = page_layout(self, margins=(28, 22, 12, 0))
        head = PageHeader("Diagnostics")
        copy = QPushButton("Copy report")
        copy.setToolTip("Copy these details and recent log lines to the clipboard")
        copy.clicked.connect(self.copy_report)
        problem = QPushButton("Report a problem…")
        problem.setToolTip("Save a report with phone numbers, addresses and names removed, "
                           "and open a new issue on GitHub to attach it to")
        problem.clicked.connect(self.report_problem)
        setup = QPushButton("Set-up check")
        setup.setToolTip("What OmniHook needs on this computer to take calls")
        setup.clicked.connect(lambda: ctx.command("navigate", "setup"))
        head.row.addWidget(setup)
        head.row.addWidget(copy)
        head.row.addWidget(problem)
        outer.addWidget(head)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        host = QWidget()
        col = QVBoxLayout(host)
        col.setContentsMargins(0, 0, 16, 24)
        col.setSpacing(16)
        scroll.setWidget(host)
        outer.addWidget(scroll, 1)

        grid = QGridLayout()
        grid.setSpacing(16)
        self.link = KeyValueCard("Connection", ["Phone", "Address", "State", "Negotiated codec"])
        self.audio = KeyValueCard("Call audio", [
            "Status", "Codec", "Sample rate", "SCO packet size", "Link set up by",
            "Echo cancellation", "Speaker", "Microphone", "Playback drops", "Packet sizes"])
        self.phone = KeyValueCard("Phone status", ["Battery", "Signal", "Network", "Roaming"])
        self.system = KeyValueCard("System", ["OmniHook", "Python", "Qt", "Platform"])
        grid.addWidget(self.link, 0, 0)
        grid.addWidget(self.phone, 0, 1)
        grid.addWidget(self.audio, 1, 0)
        grid.addWidget(self.system, 1, 1)
        from telephony.capabilities import Capabilities
        self.calls = KeyValueCard("Call features (from the phone)",
                                  [k for k, _ in Capabilities().matrix()] + ["Current calls", "Pending"])
        grid.addWidget(self.calls, 2, 0, 1, 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        col.addLayout(grid)

        logc = Card("Log")
        bar = QHBoxLayout()
        self._level = QComboBox()
        for name, lv in (("Info and above", logging.INFO), ("Debug", logging.DEBUG),
                         ("Warnings and errors", logging.WARNING)):
            self._level.addItem(name, lv)
        self._level.currentIndexChanged.connect(self._reload_log)
        self._filter = SearchField("Filter log")
        self._filter.textChanged.connect(self._reload_log)
        bar.addWidget(self._filter, 1)
        bar.addWidget(self._level)
        logc.body.addLayout(bar)
        self._text = QPlainTextEdit()
        self._text.setReadOnly(True)
        self._text.setMaximumBlockCount(3000)
        self._text.setMinimumHeight(260)
        self._text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        logc.body.addWidget(self._text)
        col.addWidget(logc)

        from PyQt6.QtCore import QT_VERSION_STR
        self.system.set("OmniHook", __version__)
        self.system.set("Python", platform.python_version())
        self.system.set("Qt", QT_VERSION_STR)
        self.system.set("Platform", f"{platform.system()} {platform.release()}")

        log_handler.bus.record.connect(self._append)
        ctx.state.changed.connect(self._on_state)
        for f in ("connection", "codec", "phone", "audio_link", "capabilities", "calls"):
            self._on_state(f)
        self._reload_log()

    # ── state ──
    def _on_state(self, name: str):
        st = self.ctx.state
        if name == "capabilities":
            caps = st.capabilities
            for k, ok in caps.matrix():
                self.calls.set(k, ("Yes" if ok else "No") if caps.known else "Unknown")
        if name in ("calls", "pending_op"):
            self.calls.set("Current calls", "; ".join(
                f"#{c.hfp_index} {c.direction} {c.status.label}{' (conference)' if c.multiparty else ''}"
                for c in st.calls) or "None")
            self.calls.set("Pending", st.pending_op or "None")
        if name in ("connection", "device_name", "device_path", "codec"):
            self.link.set("Phone", st.device_name)
            addr = st.device_path.rsplit("dev_", 1)[-1].replace("_", ":") if st.device_path else ""
            self.link.set("Address", addr)
            self.link.set("State", st.connection.value.replace("_", " ").capitalize())
            self.link.set("Negotiated codec", _CODECS.get(st.codec, st.codec) if st.connected else "")
        if name == "phone":
            p = st.phone
            self.phone.set("Battery", f"{p.battery}/5 (about {p.battery_percent}%)" if p.battery is not None else "")
            self.phone.set("Signal", f"{p.signal}/5" if p.signal is not None else "")
            self.phone.set("Network", None if p.service is None else ("Available" if p.service else "No service"))
            self.phone.set("Roaming", None if p.roaming is None else ("Yes" if p.roaming else "No"))
        if name == "audio_link":
            a = st.audio_link or {}
            if not a:
                return
            running = a.get("running")
            ended = a.get("ended")
            status = "Active" if running else (
                f"Last call, ended {time.strftime('%H:%M:%S', time.localtime(ended))}" if ended else "Idle")
            self.audio.set("Status", status)
            self.audio.set("Codec", a.get("codec"))
            rate = a.get("sample_rate")
            self.audio.set("Sample rate", f"{rate // 1000} kHz ({rate} Hz)" if rate else "")
            self.audio.set("SCO packet size", f"{a.get('sco_mtu')} bytes" if a.get("sco_mtu") else "")
            self.audio.set("Link set up by", a.get("transport"))
            self.audio.set("Echo cancellation", "On (WebRTC)" if a.get("echo_cancel") else "Off")
            self.audio.set("Speaker", self._describe(a.get("output"), ad.list_outputs))
            self.audio.set("Microphone", self._describe(a.get("input"), ad.list_inputs))
            dropped = a.get("playback_dropped_bytes", 0) or 0
            ms = dropped / ((rate or 8000) * 2) * 1000
            self.audio.set("Playback drops", "None" if not dropped else f"{ms:.0f} ms of audio")
            sizes = a.get("rx_packet_sizes") or {}
            self.audio.set("Packet sizes", ", ".join(f"{k} B × {v}" for k, v in sizes.items()))

    _desc_cache: dict = {}

    def _describe(self, name, lister):
        if not name or name == "(default)":
            return "System default"
        if name in ("handsfree_ec_sink", "handsfree_ec_source"):
            return "Echo-cancelled default device"
        if name not in self._desc_cache:
            self._desc_cache[name] = ad.describe(name, lister())
        return self._desc_cache[name]

    # ── log ──
    def _accept(self, level: int, text: str) -> bool:
        if level < (self._level.currentData() or logging.INFO):
            return False
        q = self._filter.text().strip().casefold()
        return not q or q in text.casefold()

    def _reload_log(self):
        lines = [t for lv, t in list(self._log.buffer) if self._accept(lv, t)]
        self._text.setPlainText("\n".join(lines[-1500:]))
        self._text.moveCursor(QTextCursor.MoveOperation.End)

    def _append(self, level: int, text: str):
        if self._accept(level, text):
            sb = self._text.verticalScrollBar()
            at_end = sb.value() >= sb.maximum() - 4
            self._text.appendPlainText(text)
            if at_end:
                sb.setValue(sb.maximum())

    def report(self) -> str:
        out = [f"OmniHook diagnostics — {time.strftime('%Y-%m-%d %H:%M:%S')}", ""]
        for card in (self.link, self.audio, self.phone, self.calls, self.system):
            out.append(f"[{card.title}]")
            out += [f"{k}: {v}" for k, v in card.items()]
            out.append("")
        out.append("Recent log:")
        out += [t for lv, t in list(self._log.buffer)[-200:] if lv >= logging.INFO]
        return "\n".join(x for x in out)

    def _private_names(self) -> list[str]:
        """Contact names (whole and each longer part) and the phone's own name."""
        names: list[str] = []
        try:
            for c in self.ctx.contacts.all():
                for n in (getattr(c, "display_name", ""), getattr(c, "effective_name", "")):
                    if n:
                        names.append(n)
                        names += [w for w in n.split() if len(w) >= 4]
        except Exception:
            pass
        names.append(getattr(self.ctx.state, "device_name", "") or "")
        return names

    def safe_report(self) -> str:
        from pathlib import Path
        from core.services.report import redact
        text = self.report().replace(str(Path.home()), "~")
        return redact(text, self._private_names())

    def copy_report(self):
        QGuiApplication.clipboard().setText(self.safe_report())

    def report_problem(self, title: str = ""):
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QDesktopServices
        from core.services import report
        path = report.save(self.safe_report())
        logging.getLogger(__name__).info("Problem report saved (%d bytes)", path.stat().st_size)
        QDesktopServices.openUrl(QUrl(report.issue_url(title)))
        from ui.shell.components.toast import show_toast
        show_toast(self, f"Report saved as ~/{path.name}.\nAttach it to the GitHub issue that "
                         "just opened, and say what happened.")
