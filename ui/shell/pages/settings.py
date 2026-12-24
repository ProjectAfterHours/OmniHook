"""Settings: phone, calling, audio, appearance, about."""
from __future__ import annotations

import logging

from PyQt6.QtCore import QProcess, Qt, QTimer
from PyQt6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QHBoxLayout, QLineEdit, QProgressBar, QPushButton,
    QScrollArea,
    QSlider, QVBoxLayout, QWidget,
)

from core.dialing import region_choices
from core.services import audio_devices as ad
from core.services import desktop
from core.state import CallPhase, Connection
from core.version import __version__
from ui.shell.context import ShellContext
from ui.shell.widgets import Card, PageHeader, Switch, form_row, hline, label, page_layout, palette

logger = logging.getLogger(__name__)


def _slider(lo: int, hi: int, value: int) -> QSlider:
    s = QSlider(Qt.Orientation.Horizontal)
    s.setRange(lo, hi)
    s.setValue(value)
    s.setFixedWidth(220)
    return s


class SettingsPage(QWidget):
    def __init__(self, ctx: ShellContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        outer = page_layout(self, margins=(28, 22, 12, 0))
        outer.addWidget(PageHeader("Settings"))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        host = QWidget()
        self._col = QVBoxLayout(host)
        self._col.setContentsMargins(0, 0, 16, 24)
        self._col.setSpacing(16)
        scroll.setWidget(host)
        outer.addWidget(scroll, 1)

        self._build_phone()
        self._build_calling()
        self._build_audio()
        self._build_appearance()
        from ui.shell.pages.messages_text_card import MessagesTextCard
        self.messages_text = MessagesTextCard(ctx)
        self._col.addWidget(self.messages_text)
        from ui.shell.pages.dictation_card import DictationCard
        self.dictation = DictationCard(ctx)
        self.messages_text.body.addWidget(self.dictation)     # Messages › Dictation
        if ctx.intelligence is not None:
            from ui.shell.pages.intelligence_card import IntelligenceCard
            self.intelligence = IntelligenceCard(ctx, ctx.intelligence)
            self._col.addWidget(self.intelligence)
        self._build_about()
        self._col.addStretch(1)

        ctx.state.changed.connect(self._on_state)
        if ctx.audio_devices is not None:
            ctx.audio_devices.changed.connect(self.reload_audio_devices)
        for f in ("connection", "devices", "sync", "audio", "region", "notifications_muted"):
            self._on_state(f)

    # ── Phone ────────────────────────────────────────────────────────────────
    def _build_phone(self):
        c = Card("Phone", "OmniHook connects to your phone like a car kit. "
                          "Pair the phone in GNOME Settings › Bluetooth first.")
        self._bt = Switch()
        self._bt.setAccessibleName("Bluetooth")
        self._bt.toggled.connect(lambda on: self.ctx.command("bt_power", on))
        c.body.addWidget(form_row("Bluetooth", self._bt, "Turn the computer's Bluetooth on or off"))
        c.body.addWidget(hline())

        self._device = QComboBox()
        self._device.setMinimumWidth(240)
        self._device.setAccessibleName("Phone")
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        h.addWidget(self._device)
        self._connect = QPushButton("Connect")
        self._connect.setProperty("kind", "primary")
        self._connect.clicked.connect(self._on_connect)
        h.addWidget(self._connect)
        c.body.addWidget(form_row("Phone", row))
        self._conn_status = label("", "caption")
        c.body.addWidget(self._conn_status)
        c.body.addWidget(hline())

        self._sync_btn = QPushButton("Sync now")
        self._sync_btn.clicked.connect(lambda: self.ctx.command("sync"))
        self._sync_lbl = label("", "caption")
        sync_row = form_row("Contacts", self._sync_btn, "")
        sync_row.layout().itemAt(0).layout().addWidget(self._sync_lbl)
        c.body.addWidget(sync_row)
        self._export_btn = QPushButton("Export…")
        self._export_btn.setAccessibleName("Export contacts")
        self._export_btn.clicked.connect(self._export_contacts)
        c.body.addWidget(form_row(
            "Export contacts", self._export_btn,
            "Saves your synced contacts as a CSV file that Google Contacts can import. "
            "Nothing on the phone changes."))
        self._col.addWidget(c)

    def _export_contacts(self):
        from pathlib import Path
        from PyQt6.QtWidgets import QFileDialog, QMessageBox
        from core.services import export
        from ui.shell.components.toast import show_toast
        contacts = self.ctx.contacts.all()
        if not contacts:
            show_toast(self, "No contacts to export yet. Sync with your phone first.")
            return
        folder = Path.home() / "Documents"
        start = str((folder if folder.is_dir() else Path.home()) / export.default_filename())
        path, _ = QFileDialog.getSaveFileName(self, "Export contacts", start,
                                              "CSV for Google Contacts (*.csv)")
        if not path:
            return
        if not path.lower().endswith(".csv"):
            path += ".csv"
        try:
            n = export.write_google_csv(path, contacts)
        except OSError as e:
            QMessageBox.warning(self, "Export contacts", f"Couldn't save the file:\n{e.strerror or e}")
            return
        show_toast(self, f"Exported {n} contacts to {Path(path).name}")

    def _on_connect(self):
        st = self.ctx.state
        if st.connected and self._device.currentData() == st.device_path:
            self.ctx.command("disconnect")
        elif self._device.currentData():
            self.ctx.command("connect", self._device.currentData())

    # ── Calling ──────────────────────────────────────────────────────────────
    def _build_calling(self):
        c = Card("Calling")
        self._region = QComboBox()
        self._region.setEditable(True)
        self._region.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._region.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self._region.completer().setCompletionMode(self._region.completer().CompletionMode.PopupCompletion)
        self._region.setMinimumWidth(260)
        self._region.setAccessibleName("Country or region")
        self._region.addItem("Not set — dial exactly as typed", "")
        for code, name, cc in region_choices():
            self._region.addItem(f"{name}  (+{cc})", code)
        self._region.activated.connect(self._on_region)
        c.body.addWidget(form_row("Country or region", self._region,
                                  "Used to understand numbers typed without a + country code"))
        c.body.addWidget(hline())
        from core.services import voicemail
        self._vm = QLineEdit(voicemail.number())
        self._vm.setPlaceholderText("Your own number, or *86")
        self._vm.setAccessibleName("Voicemail number")
        self._vm.setMinimumWidth(200)
        self._vm.editingFinished.connect(
            lambda: self._vm.setText(voicemail.set_number(self._vm.text())))
        c.body.addWidget(form_row("Voicemail number", self._vm,
                                  "What Call voicemail on the Dialer dials. " + voicemail.HINT))
        c.body.addWidget(hline())
        self._mute_notif = Switch()
        self._mute_notif.setAccessibleName("Silence incoming calls")
        self._mute_notif.toggled.connect(lambda on: self.ctx.command("notifications_muted", on))
        c.body.addWidget(form_row("Silence incoming calls", self._mute_notif,
                                  "Calls still show, but OmniHook won't ring"))
        self._links_line = hline()
        c.body.addWidget(self._links_line)
        # Phone links (tel:) clicked in a browser or another app. Only shown
        # when another app has taken them over: otherwise there's nothing to do.
        self._links_btn = QPushButton("Open them in OmniHook")
        self._links_btn.clicked.connect(self._make_links_default)
        self._links_row = form_row("Phone links", self._links_btn, "")
        c.body.addWidget(self._links_row)
        self._links_note = label("", "caption", wrap=True)
        c.body.addWidget(self._links_note)
        c.body.addWidget(hline())
        # Click to dial in any app: OmniHook's GNOME Shell extension.
        from core.services import gnome_dial
        btns = QWidget()
        bh = QHBoxLayout(btns)
        bh.setContentsMargins(0, 0, 0, 0)
        bh.setSpacing(8)
        self._dial_logout = QPushButton("Log out…")
        self._dial_logout.setToolTip("Log out of this computer now, to finish turning it on")
        self._dial_logout.clicked.connect(self._log_out)
        self._dial_on = QPushButton()                      # Install / Enable
        self._dial_on.setProperty("kind", "primary")
        self._dial_on.clicked.connect(self._dial_turn_on)
        self._dial_open = QPushButton("Open Extensions")
        self._dial_open.setToolTip("GNOME's Extensions app, where it shows as OmniHook Click to Dial")
        self._dial_open.clicked.connect(lambda: gnome_dial.open_extensions())
        self._dial_btn = QPushButton("Remove")
        self._dial_btn.clicked.connect(lambda: self._show_dial_ext(gnome_dial.remove()))
        for b in (self._dial_logout, self._dial_on, self._dial_open, self._dial_btn):
            bh.addWidget(b)
        self._dial_row = form_row("Click to dial in any app", btns,
                                  f"Highlight a phone number anywhere and press {gnome_dial.SHORTCUT}: "
                                  "it opens in the Dialer, ready to call")
        c.body.addWidget(self._dial_row)
        self._dial_note = label("", "caption", wrap=True)
        self._dial_note.setTextFormat(Qt.TextFormat.RichText)
        c.body.addWidget(self._dial_note)
        self._col.addWidget(c)
        self._show_links()
        self._show_dial_ext()
        # Follows the switch in GNOME Extensions while Settings is open.
        self._dial_poll = QTimer(self, interval=3000)
        self._dial_poll.timeout.connect(lambda: self._show_dial_ext())

    def _show_links(self):
        from core.services import tel
        on = tel.is_default()
        for w in (self._links_line, self._links_row, self._links_note):
            w.setVisible(not on)
        self._links_btn.setVisible(not on)
        self._links_note.setText(
            "Clicking a phone number in Firefox, Chrome, Brave or another app opens it in the "
            "Dialer, ready to call." if on else
            "Clicking a phone number in a browser or another app can open it in OmniHook's "
            "Dialer, ready to call. Your browser may ask once which app to use.")

    def _make_links_default(self):
        from core.services import tel
        tel.make_default()
        self._show_links()

    def _show_dial_ext(self, st: str = ""):
        from core.services import gnome_dial as g
        st = st or g.status()
        self._dial_row.setVisible(st != g.UNAVAILABLE)
        self._dial_note.setVisible(st != g.UNAVAILABLE)
        installed = st != g.OFF
        self._dial_on.setText("Install" if st == g.OFF else "Enable")
        self._dial_on.setVisible(st in (g.OFF, g.DISABLED))
        self._dial_open.setVisible(installed and bool(g.extensions_app()))
        self._dial_btn.setVisible(installed)
        self._dial_logout.setVisible(st == g.NEEDS_LOGIN)
        idle = self.ctx.state.call.phase == CallPhase.IDLE    # logging out would end a call
        self._dial_logout.setEnabled(idle)
        self._dial_logout.setToolTip("Log out of this computer now, to finish turning it on"
                                     if idle else "Not during a call")
        p = palette()
        word, color, rest = {
            g.ON: ("Enabled", p.success, ""),
            g.DISABLED: ("Disabled", p.danger, "Switched off in GNOME Extensions. Click Enable, or "
                         "switch it on there."),
            g.NEEDS_LOGIN: ("Installed", p.danger, "Log out and back in to finish: GNOME only loads "
                            "new extensions when you log in."),
            g.BLOCKED: ("Disabled", p.danger, "All extensions are switched off in GNOME Extensions."),
            g.OFF: ("Not installed", p.text_muted, "Installs a small GNOME extension, OmniHook Click "
                    "to Dial. You'll need to log out and back in once."),
        }.get(st, ("", p.text_muted, ""))
        self._dial_note.setText(f'<span style="color:{color}; font-weight:600">{word}</span>'
                                + (f" · {rest}" if rest else ""))

    def _dial_turn_on(self):
        from core.services import gnome_dial as g
        self._show_dial_ext(g.install() if g.status() == g.OFF else g.enable())

    def _log_out(self):
        # GNOME asks to confirm, and lists anything still open.
        QProcess.startDetached("gnome-session-quit", ["--logout"])

    def _on_region(self, idx: int):
        code = self._region.itemData(idx)
        if code:
            self.ctx.command("region", code)

    # ── Audio ────────────────────────────────────────────────────────────────
    def _build_audio(self):
        c = Card("Audio")
        self._out = QComboBox()
        self._out.setMinimumWidth(260)
        self._out.setAccessibleName("Speaker")
        self._out.activated.connect(lambda i: self.ctx.command("audio_output", self._out.itemData(i)))
        test = QPushButton("Test")
        test.clicked.connect(lambda: ad.play_test_tone(self._out.currentData() or ""))
        out_row = QWidget()
        oh = QHBoxLayout(out_row)
        oh.setContentsMargins(0, 0, 0, 0)
        oh.setSpacing(8)
        oh.addWidget(self._out)
        oh.addWidget(test)
        c.body.addWidget(form_row("Speaker", out_row))

        self._in = QComboBox()
        self._in.setMinimumWidth(260)
        self._in.setAccessibleName("Microphone")
        self._in.activated.connect(lambda i: self.ctx.command("audio_input", self._in.itemData(i)))
        self._mic_btn = QPushButton("Test")
        self._mic_btn.setCheckable(True)
        self._mic_btn.toggled.connect(self._mic_test)
        in_row = QWidget()
        ih = QHBoxLayout(in_row)
        ih.setContentsMargins(0, 0, 0, 0)
        ih.setSpacing(8)
        ih.addWidget(self._in)
        ih.addWidget(self._mic_btn)
        c.body.addWidget(form_row("Microphone", in_row))
        self._meter = QProgressBar()
        self._meter.setRange(0, 100)
        self._meter.setTextVisible(False)
        self._meter.setVisible(False)
        c.body.addWidget(self._meter)
        self._mic_proc = None
        self._mic_timer = QTimer(self, singleShot=True, interval=8000)
        self._mic_timer.timeout.connect(lambda: self._mic_btn.setChecked(False))

        c.body.addWidget(hline())
        a = self.ctx.state.audio
        self._vol = _slider(0, 100, a.volume)
        self._vol.valueChanged.connect(lambda v: self.ctx.command("volume", v))
        c.body.addWidget(form_row("Call volume", self._vol))
        self._ring = _slider(0, 100, a.ring_volume)
        self._ring.valueChanged.connect(lambda v: self.ctx.command("ring_volume", v))
        c.body.addWidget(form_row("Ringtone volume", self._ring))
        self._mic = _slider(0, 150, a.mic_sensitivity)
        self._mic.valueChanged.connect(lambda v: self.ctx.command("mic_sensitivity", v))
        c.body.addWidget(form_row("Microphone level", self._mic, "Applied when a call starts"))
        c.body.addWidget(hline())
        self._ec = Switch()
        self._ec.setAccessibleName("Echo cancellation")
        self._ec.setChecked(bool(getattr(self.ctx.cfg.audio, "echo_cancel", True)))
        self._ec.toggled.connect(lambda on: self.ctx.command("echo_cancel", on))
        c.body.addWidget(form_row("Echo cancellation", self._ec,
                                  "Stops the caller hearing themselves when you use speakers. "
                                  "Takes effect on the next call."))
        self._col.addWidget(c)
        self.reload_audio_devices()

    def reload_audio_devices(self):
        a = self.ctx.state.audio
        for combo, devs, cur in ((self._out, ad.list_outputs(), a.output),
                                 (self._in, ad.list_inputs(), a.input)):
            combo.blockSignals(True)
            combo.clear()
            for d in devs:
                combo.addItem(d.description, d.name)
            if cur and combo.findData(cur) < 0:
                combo.addItem(f"{cur} (not available)", cur)
            combo.setCurrentIndex(max(0, combo.findData(cur)))
            combo.blockSignals(False)

    def _mic_test(self, on: bool):
        if on:
            self._mic_btn.setText("Stop")
            self._meter.setVisible(True)
            self._mic_proc = QProcess(self)
            args = ["--record", "--raw", "--format=s16le", "--rate=16000", "--channels=1",
                    "--latency-msec=50"]
            if self._in.currentData():
                args.append(f"--device={self._in.currentData()}")
            self._mic_proc.readyReadStandardOutput.connect(self._mic_read)
            self._mic_proc.start("pacat", args)
            self._mic_timer.start()
        else:
            self._mic_btn.setText("Test")
            self._meter.setVisible(False)
            self._mic_timer.stop()
            if self._mic_proc:
                self._mic_proc.kill()
                self._mic_proc.waitForFinished(500)
                self._mic_proc = None

    def _mic_read(self):
        if self._mic_proc:
            data = bytes(self._mic_proc.readAllStandardOutput())
            self._meter.setValue(int(ad.rms_level(data[-3200:]) * 100))

    # ── Appearance ───────────────────────────────────────────────────────────
    def _build_appearance(self):
        c = Card("Appearance and startup")
        seg = QWidget()
        sh = QHBoxLayout(seg)
        sh.setContentsMargins(0, 0, 0, 0)
        sh.setSpacing(6)
        self._theme = QButtonGroup(self)
        mode = self.ctx.command("get_theme_mode") or "system"
        for i, (key, text) in enumerate((("system", "System"), ("light", "Light"), ("dark", "Dark"))):
            b = QPushButton(text)
            b.setProperty("kind", "chip")
            b.setCheckable(True)
            b.setChecked(key == mode)
            b.setProperty("mode", key)
            self._theme.addButton(b, i)
            sh.addWidget(b)
        self._theme.buttonClicked.connect(lambda b: self.ctx.command("theme_mode", b.property("mode")))
        c.body.addWidget(form_row("Theme", seg, "System follows GNOME's light/dark style"))
        c.body.addWidget(hline())
        self._login = Switch()
        self._login.setAccessibleName("Launch at login")
        self._login.setChecked(desktop.autostart_enabled())
        self._login.toggled.connect(lambda on: self.ctx.command("autostart", on))
        c.body.addWidget(form_row("Launch at login", self._login, "Starts in the background, ready for calls"))
        c.body.addWidget(hline())
        ui = self.ctx.cfg.ui
        self._start_page = QComboBox()
        self._start_page.setAccessibleName("Open on")
        for key, text in (("recents", "Recents"), ("contacts", "Contacts"), ("favorites", "Favorites"),
                          ("dialer", "Dialer"), ("messages", "Messages"),
                          ("last", "Last page used")):
            self._start_page.addItem(text, key)
        self._start_page.setCurrentIndex(max(0, self._start_page.findData(ui.start_page)))
        self._start_page.activated.connect(
            lambda i: self.ctx.command("start_page", self._start_page.itemData(i)))
        c.body.addWidget(form_row("Open on", self._start_page, "The page shown when OmniHook opens"))
        self._start_mode = QComboBox()
        self._start_mode.setAccessibleName("Start as")
        for key, text in (("full", "Full window"), ("compact", "Compact window"), ("tray", "Tray only")):
            self._start_mode.addItem(text, key)
        self._start_mode.setCurrentIndex(max(0, self._start_mode.findData(ui.start_mode)))
        self._start_mode.activated.connect(
            lambda i: self.ctx.command("start_mode", self._start_mode.itemData(i)))
        c.body.addWidget(form_row("Start as", self._start_mode,
                                  "Tray only needs a tray (GNOME: the AppIndicator extension)"))
        self._col.addWidget(c)

        w = Card("Windows")
        self._close_tray = Switch()
        self._close_tray.setAccessibleName("Keep running when closed")
        self._close_tray.setChecked(ui.close_to_tray)
        self._close_tray.toggled.connect(lambda on: self.ctx.command("close_to_tray", on))
        from PyQt6.QtWidgets import QSystemTrayIcon
        tray = QSystemTrayIcon.isSystemTrayAvailable()
        w.body.addWidget(form_row("Keep running when closed", self._close_tray,
                                  "Closing the window leaves OmniHook in the tray, connected to your phone"
                                  if tray else "No tray found, so closing the window quits OmniHook"))
        self._close_tray.setEnabled(tray)
        w.body.addWidget(hline())
        self._compact_call = Switch()
        self._compact_call.setAccessibleName("Compact window during calls")
        self._compact_call.setChecked(ui.compact_on_call)
        self._compact_call.toggled.connect(lambda on: self.ctx.command("compact_on_call", on))
        w.body.addWidget(form_row("Compact window during calls", self._compact_call,
                                  "Switches to the small window when a call starts, and back afterwards"))
        w.body.addWidget(hline())
        from ui.shell.compact import keep_above_supported
        self._on_top = Switch()
        self._on_top.setAccessibleName("Keep compact window on top")
        self._on_top.setChecked(ui.compact_on_top)
        self._on_top.toggled.connect(lambda on: self.ctx.command("compact_on_top", on))
        self._on_top.setEnabled(keep_above_supported())
        w.body.addWidget(form_row("Keep compact window on top", self._on_top,
                                  "Works on X11. On Wayland, use the window menu's \u201cAlways on Top\u201d "
                                  "(right-click the title bar)" if not keep_above_supported()
                                  else "Keeps the compact window above other windows"))
        w.body.addWidget(hline())
        open_compact = QPushButton("Open compact window")
        open_compact.clicked.connect(lambda: self.ctx.command("compact"))
        w.body.addWidget(form_row("Compact window", open_compact, "Shortcut: Ctrl+Shift+M"))
        self._col.addWidget(w)

    # ── About ────────────────────────────────────────────────────────────────
    def _build_about(self):
        c = Card("About")
        from core.services.update_check import fix_of
        c.body.addWidget(label(f"OmniHook {__version__}"
                               + (f" · fix for {fix_of(__version__)}" if fix_of(__version__) else ""),
                               "title"))
        made = label('A <a href="https://github.com/ProjectAfterHours" style="color: '
                     f'{palette().accent}; font-weight: 600; text-decoration: none">'
                     'ProjectAfterHours</a> production')
        made.setTextFormat(Qt.TextFormat.RichText)
        made.setOpenExternalLinks(True)
        made.setToolTip("github.com/ProjectAfterHours")
        c.body.addWidget(made)
        self._build_updates(c)
        c.body.addWidget(hline())
        c.body.addWidget(label(
            "OmniHook began as a fork of HandsFree for Linux by Pavel Tarlev (MIT License); "
            "that project isn't involved in OmniHook. "
            "Phone number handling uses Google's libphonenumber (via the phonenumbers package, "
            "Apache License 2.0).", "muted", wrap=True))
        self._col.addWidget(c)

    def _build_updates(self, c):
        c.body.addWidget(hline())
        self._upd_check = QPushButton("Check now")
        self._upd_get = QPushButton("Get it")
        self._upd_get.setProperty("kind", "primary")
        self._upd_get.hide()
        btns = QWidget()
        bh = QHBoxLayout(btns)
        bh.setContentsMargins(0, 0, 0, 0)
        bh.addWidget(self._upd_get)
        bh.addWidget(self._upd_check)
        # Go back one version, if a release causes a problem (installed through apt)
        self._upd_back = QPushButton()
        self._upd_back.hide()
        self._upd_back.clicked.connect(self._go_back)
        bh.addWidget(self._upd_back)
        from core.services import update_check as _uc
        self._prev_version = _uc.previous_version()
        self._rollback = None
        self._upd_row = form_row("Updates", btns, "")
        self._upd_note = label("", "caption", wrap=True)
        self._upd_row.layout().itemAt(0).layout().addWidget(self._upd_note)
        c.body.addWidget(self._upd_row)
        self._upd_auto = Switch()
        self._upd_auto.setAccessibleName("Check for updates automatically")
        from core.services import update_check as uc
        self._upd_auto.setChecked(uc.auto_enabled())
        self._upd_auto.toggled.connect(uc.set_auto)
        c.body.addWidget(form_row("Check automatically", self._upd_auto,
                                  "When OmniHook starts and once a day, asks GitHub for the latest release. "
                                  "Nothing about you or your phone is sent."))
        self._upd_check.clicked.connect(self._check_updates)
        self._upd_get.clicked.connect(self._get_update)
        u = self.ctx.updates
        if u is not None:
            u.result.connect(lambda *_: self._show_updates())
        self._show_updates()

    def _check_updates(self):
        u = self.ctx.updates
        if u is None:
            return
        self._upd_check.setEnabled(False)
        self._set_upd_note("Checking…")
        u.check()

    def _get_update(self):
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QDesktopServices
        u = self.ctx.updates
        from core.services.update_check import installed_version
        if installed_version():
            self.restart_omnihook()
            return
        rel = u.newer if u is not None else None
        if rel is None:
            return
        from core.services.update_check import open_software_updater
        if rel.apt and open_software_updater():
            return
        QDesktopServices.openUrl(QUrl(rel.url))

    # ── going back one version ───────────────────────────────────────────────
    def _in_call(self) -> bool:
        return bool(getattr(self.ctx.state, "calls", ()))

    def _show_back(self):
        from core.services.update_check import installed_version
        prev = "" if installed_version() else self._prev_version    # restart first
        self._upd_back.setVisible(bool(prev))
        if prev:
            self._upd_back.setText(f"Go back to {prev}")
            busy = self._rollback is not None
            self._upd_back.setEnabled(not busy and not self._in_call())
            self._upd_back.setToolTip("Not during a call" if self._in_call() else
                                      f"Install OmniHook {prev} again if this version causes a problem")

    def _go_back(self):
        from PyQt6.QtCore import QProcess
        from PyQt6.QtWidgets import QMessageBox
        from core.services import update_check as uc
        prev = self._prev_version
        if not prev or self._rollback is not None or self._in_call():
            return
        r = QMessageBox.question(
            self, f"Go back to OmniHook {prev}",
            f"Install OmniHook {prev} in place of {__version__}, then restart OmniHook?\n\n"
            f"Your settings, contacts and Messages stay as they are. Software Updater "
            f"won't offer {__version__} again; the next release arrives as usual.\n\n"
            "Ubuntu asks for your password.")
        if r != QMessageBox.StandardButton.Yes:
            return
        logger.info("Updates: going back to %s", prev)
        p = QProcess(self)
        p.finished.connect(lambda code, _st, prev=prev: self._went_back(code, prev))
        self._rollback = p
        cmd = uc.rollback_command(prev)
        p.start(cmd[0], cmd[1:])
        self._set_upd_note(f"Going back to {prev}…")
        self._show_back()

    def _went_back(self, code: int, prev: str):
        self._rollback = None
        if code != 0:
            logger.info("Updates: going back didn't happen (exit %d)", code)
            self._set_upd_note("Cancelled; nothing changed." if code in (126, 127) else
                               f"Couldn't go back to {prev}; nothing changed. "
                               "Try Software Updater, or run sudo apt update first.")
            self._show_back()
            return
        logger.info("Updates: went back to %s; restarting", prev)
        self._set_upd_note(f"OmniHook {prev} is installed. Restarting…", good=True)
        self.restart_omnihook()

    def restart_omnihook(self):
        """Quit, then start again once this process has gone (it's one at a time).
        Never in a call: that waits for Quit OmniHook from the tray."""
        win = self.window()
        if self._in_call() or not hasattr(win, "restart_app") or not win.restart_app():
            self._set_upd_note("Installed. Quit OmniHook from the tray after your call "
                               "and open it again to use it.")

    def _set_upd_note(self, text: str, good: bool = False):
        if self._upd_note is not None:
            self._upd_note.setText(text)
            self._upd_note.setVisible(bool(text))
            # Up to date: green, at a glance
            self._upd_note.setStyleSheet(f"color: {palette().success};" if good else "")

    def _show_updates(self):
        u = self.ctx.updates
        self._upd_check.setEnabled(u is not None and not u.busy)
        new = u.newer if u is not None else None
        from core.services.update_check import installed_version, kind_note as _kn
        waiting = installed_version()
        self._upd_get.setVisible(new is not None or bool(waiting))
        if waiting:
            self._upd_get.setText("Restart OmniHook")
            self._set_upd_note(f"OmniHook {waiting} is installed; you're running {__version__}. "
                               + _kn(waiting) + "Restart OmniHook to use it.")
        elif new is not None:
            from core.services.update_check import current, kind_note
            what = f"OmniHook {new.version} is available; you have {current()}. " + kind_note(new.version)
            if new.apt:
                self._upd_get.setText("Open Software Updater")
                self._set_upd_note(what + "Software Updater installs it, with your other updates.")
            else:
                self._upd_get.setText(f"Get OmniHook {new.version}")
                self._set_upd_note(what + "Get it opens its release page: download the .deb and "
                                   "open it to install.")
        elif u is not None and u.error:
            self._set_upd_note("Couldn't reach GitHub. Check your internet connection and try again.")
        elif u is not None and u.checked_at:
            self._set_upd_note(f"You have the latest version ({__version__}).", good=True)
        else:
            self._set_upd_note("")
        self._show_back()

    # ── State ────────────────────────────────────────────────────────────────
    def _on_state(self, name: str):
        st = self.ctx.state
        if name == "calls" and hasattr(self, "_upd_back"):
            self._show_back()
        if name in ("devices", "connection"):
            cur = self._device.currentData()
            self._device.blockSignals(True)
            self._device.clear()
            for d in st.devices:
                text = d.get("name") or d.get("address", "")
                if d.get("offline"):
                    text += "  (not nearby)"
                self._device.addItem(text, d.get("path"))
            if not st.devices:
                self._device.addItem("No paired phones", None)
            pick = st.device_path if st.connected else cur
            i = self._device.findData(pick)
            self._device.setCurrentIndex(max(0, i))
            self._device.blockSignals(False)

            self._bt.blockSignals(True)
            self._bt.setChecked(st.connection != Connection.BT_OFF)
            self._bt.blockSignals(False)
            self._device.setEnabled(st.connection != Connection.BT_OFF)
            if st.connection == Connection.CONNECTED:
                self._connect.setText("Disconnect")
                self._connect.setProperty("kind", "")
                self._conn_status.setText(f"Connected to {st.device_name}")
            elif st.connection == Connection.CONNECTING:
                self._connect.setText("Connecting…")
                self._conn_status.setText(f"Connecting to {st.device_name}…")
            elif st.connection == Connection.BT_OFF:
                self._connect.setText("Connect")
                self._conn_status.setText("Bluetooth is off")
            else:
                self._connect.setText("Connect")
                self._connect.setProperty("kind", "primary")
                self._conn_status.setText("Not connected")
            self._connect.setEnabled(st.connection not in (Connection.CONNECTING, Connection.BT_OFF)
                                     and bool(st.devices))
            self._connect.style().unpolish(self._connect)
            self._connect.style().polish(self._connect)
            self._sync_btn.setEnabled(st.connected and not st.sync.running)
        if name == "sync":
            s = st.sync
            if s.running:
                self._sync_lbl.setText("Syncing…")
            elif s.last_error:
                self._sync_lbl.setText(f"Last sync failed: {s.last_error}")
            elif s.total:
                self._sync_lbl.setText(f"{s.total} contacts")
            else:
                self._sync_lbl.setText("Synced from your phone when it connects")
            self._sync_btn.setEnabled(st.connected and not s.running)
        if name == "region":
            self._region.setCurrentIndex(max(0, self._region.findData(st.region)))
        if name == "audio":
            a = st.audio
            for s, v in ((self._vol, a.volume), (self._ring, a.ring_volume), (self._mic, a.mic_sensitivity)):
                if s.value() != v and not s.isSliderDown():
                    s.blockSignals(True)
                    s.setValue(v)
                    s.blockSignals(False)
        if name == "notifications_muted":
            self._mute_notif.blockSignals(True)
            self._mute_notif.setChecked(st.notifications_muted)
            self._mute_notif.blockSignals(False)

    def showEvent(self, e):
        super().showEvent(e)
        self.reload_audio_devices()
        self._show_links()
        self._show_dial_ext()
        self._dial_poll.start()

    def hideEvent(self, e):
        self._dial_poll.stop()
        self._mic_btn.setChecked(False)
        super().hideEvent(e)
