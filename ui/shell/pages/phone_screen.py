"""Phone screen: a set-up checklist, then the phone's screen in a window.

Each step the user has to do gets a row (green done, red to do, grey not
yet), so it's clear what's left. When everything is green, "Open phone
screen" starts scrcpy (core/services/phone_screen.py). While the page is
showing it re-checks every two seconds, so plugging the phone in or
tapping Allow turns the rows green by themselves.
"""
from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from core.services import phone_screen as ps
from ui.shell.context import ShellContext
from ui.design import icons
from ui.shell.widgets import (
    Card, PageHeader, StatusDot, clear_layout, label, page_layout, palette,
)

STEPS = [
    ("tools", "scrcpy and adb installed",
     "These free tools show the phone's screen. Install them once, in a terminal:\n"
     f"{ps.INSTALL}"),
    ("plugged", "Phone plugged into this computer",
     "Use a USB cable that carries data, not a charge-only cable. If the phone asks what "
     "the USB connection is for, any choice works."),
    ("debugging", "USB debugging turned on",
     "On the phone: Settings › About phone › tap Build number 7 times and enter your PIN. "
     "Then Settings › System › Developer options › turn on USB debugging."),
    ("allowed", "This computer allowed",
     "Unlock the phone. When it asks \u201cAllow USB debugging?\u201d, tick \u201cAlways "
     "allow from this computer\u201d and tap Allow. If nothing appears, unplug the phone "
     "and plug it in again."),
]
ROLE = {True: "success", False: "danger", None: "text_muted"}


class PhoneScreenPage(QWidget):
    def __init__(self, ctx: ShellContext, screen: ps.PhoneScreen = None, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.screen = screen or ps.PhoneScreen(parent=self)
        v = page_layout(self)
        v.addWidget(PageHeader("Phone screen"))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        body.setObjectName("Page")
        col = QVBoxLayout(body)
        col.setContentsMargins(0, 0, 8, 0)
        col.setSpacing(16)
        scroll.setWidget(body)
        v.addWidget(scroll, 1)

        self.summary = Card()
        self.headline = label("", "title")
        self.subline = label("", "muted", wrap=True)
        # A USB or Wi-Fi symbol beside the headline says how the phone is connected.
        self.link_icon = QLabel()
        self.link_icon.setFixedSize(22, 22)
        self.link_icon.setVisible(False)
        self.link = ""
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(self.link_icon, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.headline, 1)
        self.summary.body.addLayout(top)
        self.summary.body.addWidget(self.subline)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.open_btn = QPushButton("Open phone screen")
        self.open_btn.setProperty("kind", "primary")
        self.open_btn.clicked.connect(self.screen.open)
        self.close_btn = QPushButton("Close it")
        self.close_btn.clicked.connect(self.screen.close)
        self.wifi_btn = QPushButton("Switch to Wi-Fi")
        self.wifi_btn.setToolTip("Keep using the phone screen after you unplug the cable, "
                                 "until the phone restarts")
        self.wifi_btn.clicked.connect(self.screen.switch_to_wifi)
        self.usb_btn = QPushButton("Back to USB only")
        self.usb_btn.setToolTip("The phone stops accepting connections over Wi-Fi")
        self.usb_btn.clicked.connect(self.screen.stop_wifi)
        buttons.addWidget(self.open_btn)
        buttons.addWidget(self.close_btn)
        buttons.addWidget(self.wifi_btn)
        buttons.addWidget(self.usb_btn)
        buttons.addStretch(1)
        self.summary.body.addLayout(buttons)
        col.addWidget(self.summary)

        self.list = Card("Before you start")
        self._rows = QVBoxLayout()
        self._rows.setSpacing(14)
        self.list.body.addLayout(self._rows)
        self.again = QPushButton("Check again")
        self.again.clicked.connect(lambda: self.screen.refresh())
        self.list.body.addWidget(self.again, 0, Qt.AlignmentFlag.AlignLeft)
        col.addWidget(self.list)

        about = Card("Good to know")
        for t in ("Nothing is installed on the phone. scrcpy copies a small helper while the "
                  "screen is showing and removes it when you close it.",
                  "Sound stays on the phone. Calls still come through OmniHook as usual.",
                  "Switch to Wi-Fi lets you unplug the cable and keep going. It lasts until the "
                  "phone restarts; then plug in once and switch again. While it's on, the phone "
                  "accepts connections on this Wi-Fi network from computers you've allowed. "
                  "Back to USB only turns it off.",
                  "Use it with your mouse and keyboard. Right-click is Back. Alt+O turns the "
                  "phone's own screen off while you work.",
                  "USB debugging lets a computer you've allowed control the phone. Only allow "
                  "computers you trust. You can turn it off again in Developer options."):
            about.body.addWidget(label(t, "caption", wrap=True))
        col.addWidget(about)
        col.addStretch(1)

        self.buttons: dict[str, QPushButton] = {}
        self._poll = QTimer(self, interval=2000)
        self._poll.timeout.connect(lambda: self.screen.refresh())
        self.screen.changed.connect(self.refresh)
        self.refresh()

    # Checked while showing, so the rows turn green as the user works through them.
    def showEvent(self, e):
        super().showEvent(e)
        self.screen.refresh()
        self._poll.start()

    def hideEvent(self, e):
        super().hideEvent(e)
        self._poll.stop()

    def refresh(self):
        st = self.screen.status
        steps = st.steps
        name = st.model or "your phone"
        how = " over Wi-Fi" if st.wifi else ""
        if st.busy:
            self.headline.setText(st.busy)
            self.subline.setText("")
        elif st.state == ps.OPEN:
            self.headline.setText(f"Showing {name}'s screen{how}")
            self.subline.setText("It's in its own window. Close that window, or Close it here, "
                                 "to stop.")
        elif st.state == ps.READY:
            self.headline.setText(f"Ready: {name}{how}")
            default = ("Connected over Wi-Fi until the phone restarts. No cable needed."
                       if st.wifi else
                       "Show the phone's screen in a window and use it with your mouse and "
                       "keyboard. Switch to Wi-Fi to keep going without the cable.")
            self.subline.setText(st.error or st.message or default)
        elif st.state == ps.CHECKING:
            self.headline.setText("Checking…")
            self.subline.setText("")
        else:
            left = sum(1 for k in steps if steps[k] is not True)
            self.headline.setText("One step to go" if left == 1 else f"{left} steps to go")
            self.subline.setText(st.error or "Show your phone's screen on this computer over a "
                                 "USB cable. Work through the steps below, top to bottom.")
        connected = st.state in (ps.READY, ps.OPEN) and not st.busy
        self.link = ("wifi" if st.wifi else "usb") if connected else ""
        self.link_icon.setVisible(bool(self.link))
        if self.link:
            self.link_icon.setPixmap(icons.pixmap(self.link, palette().accent, 22))
            self.link_icon.setToolTip("Connected over Wi-Fi" if st.wifi else "Connected by USB cable")
        # Only offered once every step is green (a disabled primary button
        # still looks clickable).
        idle = not st.busy
        self.open_btn.setVisible(st.state == ps.READY and idle)
        self.close_btn.setVisible(st.state == ps.OPEN)
        self.wifi_btn.setVisible(st.state in (ps.READY, ps.OPEN) and not st.wifi and idle
                                 and not self.screen.wifi_address)
        self.usb_btn.setVisible((bool(self.screen.wifi_address) or st.wifi) and idle)

        clear_layout(self._rows)
        self.buttons = {}
        for key, title, detail in STEPS:
            ok = steps[key]
            row = QHBoxLayout()
            row.setSpacing(12)
            dot = StatusDot()
            dot.set_role(ROLE[ok])
            row.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)
            text = QVBoxLayout()
            text.setSpacing(2)
            t = title
            if key == "plugged" and ok and st.model:
                t = (f"{st.model} connected over Wi-Fi" if st.wifi
                     else f"{st.model} plugged in")
            text.addWidget(label(t, "" if ok is not None else "muted"))
            if ok is not True:
                text.addWidget(label(detail, "caption", wrap=True))
            row.addLayout(text, 1)
            if key == "tools" and ok is False:
                b = QPushButton("Copy command")
                b.clicked.connect(lambda: QApplication.clipboard().setText(ps.INSTALL))
                row.addWidget(b, 0, Qt.AlignmentFlag.AlignTop)
                self.buttons["copy"] = b
            holder = QWidget()
            holder.setLayout(row)
            self._rows.addWidget(holder)
