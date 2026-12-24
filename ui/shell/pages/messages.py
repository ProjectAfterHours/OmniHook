"""
Messages: Google Messages for Web inside OmniHook.

The page is Google's own (messages.google.com/web), so texts stay RCS with
everything Google Messages does. OmniHook adds what's around it:
  - new-message notifications in GNOME's style (click → the conversation),
  - the unread count on the sidebar and tray (unread chats in Google's list, or the page title's "(2) …"),
  - a Call button for the person you're texting, when they're a contact.

Sign-in and pairing are kept in ~/.config/omnihook/messages. Nothing is
sent over Bluetooth, and no message text is written to the log.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
from typing import Optional

from PyQt6.QtCore import QTimer, QUrl, Qt
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QHBoxLayout, QMenu, QPushButton, QVBoxLayout, QWidget

from core.config import CONFIG_DIR, load_pref, save_pref
from ui.shell.widgets import Card, IconButton, PageHeader, label, page_layout

logger = logging.getLogger(__name__)

HOME = "https://messages.google.com/web/conversations"
PROFILE_DIR = CONFIG_DIR / "messages"
# Pages allowed inside the view; any other link opens in the web browser.
_INSIDE = ("messages.google.com", "accounts.google.com", "accounts.youtube.com",
           "myaccount.google.com", "www.google.com", "ogs.google.com", "gds.google.com")
_UNREAD = re.compile(r"^\((\d+)\)")

try:                                         # Qt's web view (python3-pyqt6.qtwebengine)
    from PyQt6.QtWebEngineCore import (
        QWebEnginePage, QWebEnginePermission, QWebEngineProfile, QWebEngineScript,
    )
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    HAVE_WEB = True
except Exception:                            # pragma: no cover - not installed
    HAVE_WEB = False


def enabled() -> bool:
    """Messages was set up here, so it loads (in the background) at start."""
    return bool(load_pref("messages_enabled", False))


def downloads_folder():
    """The user's Downloads folder (XDG; ~/Downloads if unset)."""
    from pathlib import Path
    from PyQt6.QtCore import QStandardPaths
    p = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
    folder = Path(p) if p else Path.home() / "Downloads"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def unique_name(folder, name: str) -> str:
    """name, or "name (1).ext", "name (2).ext"… so nothing is overwritten."""
    from pathlib import Path
    name = Path(name).name or "attachment"           # no folders from the page
    if not (Path(folder) / name).exists():
        return name
    stem, ext = Path(name).stem, Path(name).suffix
    n = 1
    while (Path(folder) / f"{stem} ({n}){ext}").exists():
        n += 1
    return f"{stem} ({n}){ext}"


def show_in_files(path) -> None:
    """Open the folder in Files with the file selected (GNOME's FileManager1)."""
    import subprocess
    from PyQt6.QtCore import QUrl
    try:
        subprocess.Popen(["gdbus", "call", "--session", "--dest", "org.freedesktop.FileManager1",
                          "--object-path", "/org/freedesktop/FileManager1",
                          "--method", "org.freedesktop.FileManager1.ShowItems",
                          f"['{bytes(QUrl.fromLocalFile(str(path)).toEncoded()).decode().replace(chr(39), '%27')}']",
                          ""],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        from PyQt6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))


def unread_from_title(title: str) -> int:
    m = _UNREAD.match(title or "")
    return int(m.group(1)) if m else 0


def in_conversation(path: str) -> bool:
    """/web/conversations/<id>, not the list or "Start chat" (…/new)."""
    return bool(re.search(r"/conversations/(?!new(?:/|$))[^/]+", path or ""))


def inside(url: QUrl) -> bool:
    return url.scheme() in ("https", "about", "data", "blob") and (
        url.scheme() != "https" or url.host() in _INSIDE or url.host().endswith(".gstatic.com"))


# Reads the open conversation's name from Google's page. Several guesses,
# newest layout first; nothing found → "" and the Call button stays hidden.
_HEADER_JS = r"""
(function () {
  var sels = ['mw-conversation-header .title-name', 'mw-conversation-header h2',
              'mws-conversation-header .title-name', 'mws-conversation-header h2'];
  for (var i = 0; i < sels.length; i++) {
    var e = document.querySelector(sels[i]);
    if (e && e.textContent.trim()) return e.textContent.trim();
  }
  return '';
})()
"""


# Google's page downloads its own "Noto Color Emoji", in a newer color format
# that Qt's Chromium draws as nothing (empty reaction bar, blank emoji). The
# download is blocked, so the page falls back to the emoji font installed on
# the computer, which draws normally.
_BLOCKED_FONT = "notocoloremoji"


def blocks(url: str) -> bool:
    u = url.lower()
    return _BLOCKED_FONT in u.replace("+", "").replace("%20", "").replace("_", "")


# Easier reading: Google's page sets names in Google Sans but the messages
# in Roboto at 14 px. By default the messages, reply previews, the box you
# type in and the conversation list all use the names' font, a touch bigger.
# Settings › Messages text changes the font and size. Icons keep their own font.
DEFAULT_FONT = "Google Sans"
DEFAULT_SIZE = 16
SIZES = (13, 20)
_NOT_ICON = ':not(mws-icon):not(mat-icon):not([class*="icon"])'


def text_prefs() -> tuple[str, int]:
    """The chosen Messages font and size (px), from prefs.json."""
    font = str(load_pref("messages_font", DEFAULT_FONT) or DEFAULT_FONT)
    try:
        size = int(load_pref("messages_font_size", DEFAULT_SIZE))
    except (TypeError, ValueError):
        size = DEFAULT_SIZE
    return font, min(max(size, SIZES[0]), SIZES[1])


def reading_css(font: str = DEFAULT_FONT, size: int = DEFAULT_SIZE) -> str:
    family = '"%s"' % (re.sub(r"[^\w .-]", "", font).strip() or DEFAULT_FONT)
    areas = ("mws-messages-list", "mws-message-compose", "mws-conversations-list")
    every = ", ".join(f"{a}, {a} *{_NOT_ICON}" for a in areas)
    return (
        f"{every} {{ font-family: {family}, Roboto, arial, sans-serif, \"Noto Color Emoji\" !important; }} "
        "mws-messages-list .text-msg-content, mws-messages-list .replied-to-message-content, "
        "mws-message-compose .input, mws-conversations-list .conversation-name "
        f"{{ font-size: {size}px !important; line-height: {size + 6}px !important; }} "
        "mws-conversations-list mws-conversation-snippet, mws-conversations-list mws-conversation-snippet * "
        f"{{ font-size: {size - 1}px !important; line-height: {size + 5}px !important; }}"
    )


READING_CSS = reading_css()
_READING_JS = """
(function () {
  var s = document.getElementById('omnihook-reading');
  if (!s) {
    s = document.createElement('style');
    s.id = 'omnihook-reading';
    (document.head || document.documentElement).appendChild(s);
  }
  s.textContent = %s;
})();
"""


# Counts unread chats in Google's conversation list. Google's own unread mark
# isn't documented, so: an unread attribute or class if there is one, else a
# bold name (what you see). -1: the list isn't there (signed out, or Google
# changed it), so the page title's count is used instead.
_UNREAD_JS = r"""
(function () {
  if (!document.querySelector('mws-conversations-list')) return -1;
  var links = Array.from(document.querySelectorAll('a[href*="/web/conversations/"]'))
    .filter(function (a) { return !/\/new$/.test(new URL(a.href).pathname); });
  var n = 0;
  links.forEach(function (a) {
    if (location.pathname === new URL(a.href).pathname) return;   // the one open
    var item = a.closest('mws-conversation-list-item') || a;
    var marked = item.querySelector('[data-e2e-is-unread="true"]') ||
                 a.getAttribute('data-e2e-is-unread') === 'true' ||
                 /(^|\s)unread(\s|$)/.test(a.className) || /(^|\s)unread(\s|$)/.test(item.className);
    var name = a.querySelector('[data-e2e-conversation-name], h2.name, .name');
    var bold = name && parseInt(getComputedStyle(name).fontWeight, 10) >= 600;
    if (marked || bold) n++;
  });
  return n;
})()
"""


def unread_count(from_list, from_title: int) -> int:
    """The higher of the two: Google drops the title's "(1)" a few seconds
    after its page is on screen, while the chat stays unread in the list."""
    try:
        listed = int(from_list)
    except (TypeError, ValueError):
        listed = -1
    return max(listed, from_title, 0)


# Opens the conversation whose name is given, from Google's conversation list.
# Already open (the notification click worked) → nothing to do.
_OPEN_JS = r"""
(function (name) {
  var want = name.trim().toLowerCase();
  var links = Array.from(document.querySelectorAll('a[href*="/web/conversations/"]'))
    .filter(function (a) { return !/\/new$/.test(new URL(a.href).pathname); });
  function nameOf(a) {
    var t = a.querySelector('[data-e2e-conversation-name], h2.name, .name');
    return (t ? t.textContent : '').trim().toLowerCase();
  }
  // an exact name first, then one that starts with it
  var hit = links.find(function (a) { return nameOf(a) === want; }) ||
            links.find(function (a) { return want && nameOf(a).indexOf(want) === 0; });
  if (!hit) return false;
  if (location.pathname !== new URL(hit.href).pathname) hit.click();
  return true;
})(%s)
"""


# Types dictated text into Google's message box, as if typed (so the page's
# Send button notices it), after what's already there. False: no box open.
_INSERT_JS = r"""
(function (t) {
  var box = document.querySelector(
      'mws-message-compose textarea, mws-message-compose [contenteditable="true"], ' +
      'mws-autosize-textarea textarea');
  if (!box) return false;
  box.focus();
  var cur = (box.value !== undefined) ? box.value : box.textContent;
  if (cur && !/\s$/.test(cur)) t = ' ' + t;
  if (box.setSelectionRange) { var n = box.value.length; box.setSelectionRange(n, n); }
  if (!document.execCommand('insertText', false, t)) {
    if (box.value !== undefined) box.value += t; else box.textContent += t;
    box.dispatchEvent(new Event('input', {bubbles: true}));
  }
  return true;
})(%s)
"""


if HAVE_WEB:
    from PyQt6.QtWebEngineCore import QWebEngineUrlRequestInterceptor

    class _FontBlock(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self, info):
            if blocks(info.requestUrl().toString()):
                info.block(True)
                if not getattr(self, "_said", False):
                    self._said = True
                    logger.info("Messages: using this computer's emoji font")

    class _Page(QWebEnginePage):
        """Keeps Google's page in; links to anything else open in the browser."""

        def acceptNavigationRequest(self, url, nav_type, is_main_frame):
            if is_main_frame and not inside(url):
                QDesktopServices.openUrl(url)
                return False
            return super().acceptNavigationRequest(url, nav_type, is_main_frame)

        def javaScriptConsoleMessage(self, *_args):
            pass                    # Google's page chatter stays out of the terminal and log

        def createWindow(self, _type):
            # target=_blank links: catch the URL in a throwaway page, open it outside.
            tmp = QWebEnginePage(self.profile(), self)

            def go(u, tmp=tmp):
                if u.isValid() and not u.isEmpty():
                    QDesktopServices.openUrl(u)
                    tmp.deleteLater()
            tmp.urlChanged.connect(go)
            return tmp


class MessagesPage(QWidget):
    def __init__(self, ctx, host=None, parent=None):
        super().__init__(parent)
        self.ctx, self.host = ctx, host
        self._downloads: list = []          # attachments being saved (kept alive)
        self._saved: dict = {}              # notification id → saved file
        self.view = None
        self.page = None
        self.profile = None
        self._notes: dict[int, object] = {}       # desktop notification id → web notification
        self._peer = ""                            # the open conversation's name or number
        v = page_layout(self, spacing=12)
        head = PageHeader("Messages")
        # Dictation (Speech Note): talk, the words appear in the message box.
        from core.services.dictation import Dictation
        self.dictation = Dictation(parent=self)
        self.dictation.phase_changed.connect(self._on_dictation)
        self.dictation.text.connect(self._insert_text)
        self.dictation.failed.connect(self._dictation_failed)
        # Not set up yet: the button offers to download and set up Speech Note.
        from core.services import speech_note_setup as sn
        self._setup = sn.controller()
        self._setup.progress.connect(self._setup_progress)
        self._setup.finished.connect(self._setup_finished)
        self._can_setup = bool(shutil.which("flatpak"))
        self._in_conv = False
        self._chime_stop = True                # a call cancelling it stays silent
        self.call_btn = QPushButton("Call")
        self.call_btn.setProperty("kind", "primary")
        from ui.design import icons
        self.call_btn.setIcon(icons.icon("phone", "#ffffff", 16))
        self.call_btn.clicked.connect(self._call_peer)
        self.call_btn.hide()
        head.row.addWidget(self.call_btn)
        self.more = IconButton("more", "More")
        self.more.clicked.connect(self._menu)
        self.more.hide()
        head.row.addWidget(self.more)
        v.addWidget(head)

        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        v.addLayout(self.body, 1)
        v.addWidget(self._dictate_bar())
        self.intro = self._intro()
        self.body.addWidget(self.intro)
        # Shown instead of Google's page until the conversation list is there:
        # while it starts, Google's page briefly shows its pairing screen and
        # reloads, which looks like a flash.
        self.loading = label("Loading your messages…", "muted")
        self.loading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.loading.hide()
        self.body.addWidget(self.loading, 1)
        self._ready_poll = QTimer(self, interval=250)
        self._ready_poll.timeout.connect(self._check_ready)
        self._ready_waited = 0
        self._peer_timer = QTimer(self, singleShot=True, interval=700)
        self._unread_poll = QTimer(self, interval=3000)
        self._unread_poll.timeout.connect(self._check_unread)
        self._title_unread = 0
        self._peer_timer.timeout.connect(self._read_peer)
        ctx.state.set("messages_on", HAVE_WEB and enabled())
        ctx.state.changed.connect(self._on_state)
        if HAVE_WEB and enabled():
            self.intro.hide()                  # already set up: no set-up card
            self.loading.show()
            # Loads in the background for notifications, but only once the phone
            # has connected: loading it during the handshake can drop the phone.
            from core.services.startup import after_phone_connects
            after_phone_connects(ctx.state, self.start, self, name="Messages")

    # ── text font and size (Settings › Messages text) ─────────────────────────
    def _on_state(self, name: str):
        if name == "messages_text" and self.ctx.state.messages_text:
            self._apply_text(*self.ctx.state.messages_text)
        elif name == "call":
            if self.ctx.state.in_call:
                self._chime_stop = False
                self.dictation.cancel()        # the call needs the mic
            self._update_mic()

    # ── dictation ────────────────────────────────────────────────────────────
    def _update_mic(self):
        show = ((self.dictation.available or self._can_setup)
                and self.page is not None and self._in_conv)
        self.dictate_bar.setVisible(show)
        in_call = self.ctx.state.in_call
        self.mic_btn.setEnabled(not in_call)
        if in_call:
            self.mic_btn.setToolTip("Dictation is off during a call")
        elif not self.dictation.active:
            self.mic_btn.setToolTip("Dictate a message (Speech Note)")
        if not show and self.dictation.active:
            self.dictation.cancel()

    def _dictate_bar(self) -> QWidget:
        """Under the conversation, by Google's message box: Dictate, a level
        meter while listening, and what's happening."""
        from audio.mic_level import MicLevel
        from ui.shell.components.controls import LevelBar
        bar = QWidget()
        row = QHBoxLayout(bar)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        self.mic_btn = IconButton("mic", "Dictate a message (Speech Note)", kind="chip",
                                  size=16, text="Dictate message", checked_role="accent")
        self.mic_btn.setCheckable(True)
        self.mic_btn.clicked.connect(self._mic_clicked)
        # On the right, under Google's Send button: status, meter, button.
        self.dictate_note = label("", "muted")
        self.dictate_note.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.dictate_note, 1)
        from ui.shell.widgets import Spinner
        self.dictate_spin = Spinner(16)        # while Speech Note gets ready (or writes)
        self.dictate_spin.hide()
        row.addWidget(self.dictate_spin, 0, Qt.AlignmentFlag.AlignVCenter)
        self.mic_meter = LevelBar(bar)
        self.mic_meter.setFixedSize(160, 4)
        self.mic_meter.show()
        self.mic_meter.setVisible(False)
        row.addWidget(self.mic_meter, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.mic_btn)
        self._mic_level = MicLevel()
        self._meter_timer = QTimer(self, interval=50)
        self._meter_timer.timeout.connect(lambda: self.mic_meter.push(self._mic_level.level))
        bar.hide()
        self.dictate_bar = bar
        return bar

    def _mic_clicked(self):
        # The start chime plays when Speech Note is really listening, not on
        # this click (it may still be starting or loading its model).
        from core.services import speech_note_setup as sn
        if self._setup.busy:
            self.mic_btn.setChecked(False)
            return
        if self.dictation.phase in ("idle", "off"):
            st = sn.status()
            if st != sn.READY:
                self.mic_btn.setChecked(False)
                from ui.shell.pages.dictation_card import offer_setup
                offer_setup(self, st)
                return
            self.dictation.refresh()
        self._chime_stop = True
        self.dictation.toggle()
        self.mic_btn.setChecked(self.dictation.active)

    def _on_dictation(self, phase: str):
        listening = phase == "listening"
        self.mic_btn.setChecked(phase in ("starting", "listening", "finishing"))
        self.mic_btn.setText({"listening": "Stop", "starting": "Cancel"}.get(phase, "Dictate message"))
        text = {"starting": "Getting ready… talk after the chime",
                "listening": "Listening… pause or click Stop when you're done",
                "finishing": "Writing it down…"}.get(phase, "")
        self.dictate_note.setText(text)
        self.dictate_spin.setVisible(phase in ("starting", "finishing"))
        self.mic_btn.setToolTip({"listening": "Stop dictating",
                                 "starting": "Cancel"}.get(phase, "Dictate a message (Speech Note)"))
        was = getattr(self, "_was_listening", False)
        self._was_listening = listening
        if listening:
            if not was:
                from audio import chime
                chime.play("start")            # ready: talk now
            self._mic_level.start()
            self._meter_timer.start()
            self.mic_meter.setVisible(True)
        else:
            self._mic_level.stop()
            self._meter_timer.stop()
            self.mic_meter.level = 0.0
            self.mic_meter.setVisible(False)
            if was and self._chime_stop:
                from audio import chime
                chime.play("stop")

    def _insert_text(self, text: str):
        if self.page is None:
            return
        if self.view is not None:
            self.view.setFocus()
        self.page.runJavaScript(_INSERT_JS % json.dumps(text), 0, self._inserted)

    def _inserted(self, ok):
        if not ok:
            # No message box (Google changed its page?): the words are still
            # in Speech Note's note.
            logger.info("Dictation: no message box found")
            self._note_for_a_while("Couldn't find the message box: the words are in Speech Note")

    def _dictation_failed(self, why: str):
        self._note_for_a_while(why, 15000)
        from core.services import dictation as d
        if why == d.ACTIONS_OFF_HELP:
            from ui.shell.pages.dictation_card import offer_setup
            offer_setup(self)

    def _setup_progress(self, text: str, pct: int):
        self.dictate_spin.show()
        self.dictate_note.setWordWrap(False)
        self.dictate_note.setText((text or "Setting up…") + (f" {pct}%" if 0 <= pct < 100 else ""))

    def _setup_finished(self, ok: bool, msg: str):
        self.dictate_spin.hide()
        self.dictation.refresh()
        self._update_mic()
        self._note_for_a_while("Dictation is ready: click Dictate message and talk" if ok else msg,
                               10000)

    def _note_for_a_while(self, text: str, ms: int = 6000):
        self.dictate_note.setText(text)
        self.dictate_note.setWordWrap(True)
        QTimer.singleShot(ms, lambda: self.dictation.active or self.dictate_note.setText(""))

    def _apply_text(self, font: str, size: int):
        """Use this font and size now, and on every later load of the page."""
        if self.page is None:
            return
        js = _READING_JS % json.dumps(reading_css(font, size))
        scripts = self.page.scripts()
        for old in scripts.find("omnihook-reading"):
            scripts.remove(old)
        sc = QWebEngineScript()
        sc.setName("omnihook-reading")
        sc.setSourceCode(js)
        sc.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)
        sc.setWorldId(QWebEngineScript.ScriptWorldId.ApplicationWorld)
        scripts.insert(sc)
        self.page.runJavaScript(js, QWebEngineScript.ScriptWorldId.ApplicationWorld)

    # ── set up ────────────────────────────────────────────────────────────────
    def _intro(self) -> QWidget:
        wrap = QWidget()
        outer = QVBoxLayout(wrap)
        outer.setContentsMargins(0, 0, 0, 0)
        c = Card("Google Messages on your computer")
        if HAVE_WEB:
            text = ("Text from OmniHook with Google Messages for Web: your chats stay RCS, "
                    "with typing indicators, read receipts and full-quality photos. "
                    "Pair once by signing in with your Google account or scanning a QR code "
                    "with your phone. New messages show a notification and a count on Messages.")
        else:
            text = ("Messages needs Qt's web view, which isn't installed. On Ubuntu, install "
                    "the python3-pyqt6.qtwebengine package, then restart OmniHook.")
        t = label(text, "body")
        t.setWordWrap(True)
        c.body.addWidget(t)
        if HAVE_WEB:
            self.setup_btn = QPushButton("Set up Messages")
            self.setup_btn.setProperty("kind", "primary")
            self.setup_btn.clicked.connect(self.start)
            row = QHBoxLayout()
            row.addWidget(self.setup_btn)
            row.addStretch(1)
            c.body.addLayout(row)
        outer.addWidget(c)
        outer.addStretch(1)
        return wrap

    def start(self):
        """Create the web view and load Google Messages (once)."""
        if self.view is not None or not HAVE_WEB:
            return
        save_pref("messages_enabled", True)
        self.ctx.state.set("messages_on", True)
        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        self.profile = QWebEngineProfile("handsfree-messages", self)
        self.profile.setPersistentStoragePath(str(PROFILE_DIR / "storage"))
        self.profile.setCachePath(str(PROFILE_DIR / "cache"))
        self.profile.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
        self.profile.setNotificationPresenter(self._present)
        self._font_block = _FontBlock(self)
        self.profile.setUrlRequestInterceptor(self._font_block)
        self.profile.downloadRequested.connect(self._download)
        self.page = _Page(self.profile, self)
        self._apply_text(*text_prefs())
        self.page.permissionRequested.connect(self._permission)
        self.page.titleChanged.connect(self._on_title)
        self.page.urlChanged.connect(lambda _u: self._peer_timer.start())
        self.view = QWebEngineView()
        self.view.setPage(self.page)
        self.intro.hide()
        self.loading.show()
        self.view.hide()
        self.body.addWidget(self.view, 1)
        self.more.show()
        self.view.load(QUrl(HOME))
        self._ready_waited = 0
        self._ready_poll.start()
        self._unread_poll.start()
        logger.info("Messages: Google Messages for Web loading")

    READY_JS = "!!document.querySelector('mws-conversations-list')"
    PAIRING_SHOWN_AFTER_MS = 8000     # not paired (or Google changed): show the page anyway

    def _check_ready(self):
        self._ready_waited += self._ready_poll.interval()
        if self._ready_waited >= self.PAIRING_SHOWN_AFTER_MS:
            self._reveal()
            return
        if self.page is not None:
            self.page.runJavaScript(self.READY_JS, lambda ok: ok and self._reveal())

    def _reveal(self):
        self._ready_poll.stop()
        if self.view is not None and not self.view.isVisible():
            self.loading.hide()
            self.view.show()
            logger.info("Messages: shown after %.1f s", self._ready_waited / 1000)

    def _permission(self, perm):
        # Notifications only; Google's page doesn't get the camera, mic or location.
        if perm.permissionType() == QWebEnginePermission.PermissionType.Notifications:
            perm.grant()
        else:
            logger.info("Messages: declined %s for the page", perm.permissionType().name)
            perm.deny()

    # ── unread count ─────────────────────────────────────────────────────────
    def _on_title(self, title: str):
        self._title_unread = unread_from_title(title)
        self._check_unread()

    def _check_unread(self):
        if self.page is None:
            self._set_unread(-1)
            return
        self.page.runJavaScript(_UNREAD_JS, 0, self._set_unread)

    def _set_unread(self, from_list):
        n = unread_count(from_list, self._title_unread)
        if n != getattr(self.ctx.state, "unread_messages", 0):
            self.ctx.state.set("unread_messages", n)
        if n == 0:
            self.clear_notifications()

    # ── notifications ────────────────────────────────────────────────────────
    def _looking(self) -> bool:
        h = self.host
        return bool(h and h.isActiveWindow() and self.isVisible())

    def _present(self, note):
        """A new message from Google's page → a GNOME notification."""
        logger.info("Messages: new message")
        notifier = getattr(self.host, "notifier", None)
        if self._looking() or not notifier or not notifier.available:
            note.show()
            return
        sender = note.title() or ""
        nid = notifier.notify(sender or "New message", note.message(),
                              actions=[("default", "Open")],
                              urgency=1, category="im.received")
        if nid:
            # Kept even after Google's page closes its own notification (it
            # does within seconds), so a banner clicked later still knows
            # which conversation it belongs to.
            self._notes[nid] = (note, sender)
            while len(self._notes) > 30:
                self._notes.pop(next(iter(self._notes)))
        note.show()

    def clear_notifications(self):
        """Everything is read: take our message notifications out of GNOME's
        list (the dock counts the ones left there)."""
        notifier = getattr(self.host, "notifier", None)
        if not self._notes or notifier is None:
            return
        for nid in list(self._notes):
            notifier.close(nid)
        logger.info("Messages: all read — cleared %d notification(s)", len(self._notes))
        self._notes.clear()

    # ── attachments ──────────────────────────────────────────────────────────
    def _download(self, req):
        """An attachment saved from Google's page: into Downloads, never over an
        existing file. Without this, Qt's web engine cancels every download."""
        folder = downloads_folder()
        name = unique_name(folder, req.downloadFileName() or "attachment")
        req.setDownloadDirectory(str(folder))
        req.setDownloadFileName(name)
        self._downloads.append(req)
        req.isFinishedChanged.connect(lambda r=req: self._download_done(r))
        req.accept()
        logger.info("Messages: saving an attachment (%d bytes expected)", max(0, req.totalBytes()))
        from ui.shell.components.toast import show_toast
        show_toast(self, f"Saving {name} to Downloads…")

    def _download_done(self, req):
        if not req.isFinished():
            return
        if req in self._downloads:
            self._downloads.remove(req)
        from pathlib import Path as _P
        from ui.shell.components.toast import show_toast
        path = _P(req.downloadDirectory()) / req.downloadFileName()
        if req.state() != req.DownloadState.DownloadCompleted:
            why = req.interruptReasonString() or "it was cancelled"
            logger.info("Messages: attachment not saved (%s)", why)
            show_toast(self, f"Couldn't save {path.name}: {why}")
            return
        logger.info("Messages: attachment saved (%d bytes)", req.receivedBytes())
        notifier = getattr(self.host, "notifier", None)
        if notifier is not None and notifier.available:
            nid = notifier.notify(f"Saved {path.name}", "In your Downloads folder",
                                  actions=[("default", "Open"), ("folder", "Show in Files")])
            if nid:
                self._saved[nid] = path
        else:
            show_toast(self, f"Saved {path.name} to Downloads")

    def _open_saved(self, path, key: str):
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QDesktopServices
        if key == "folder":
            show_in_files(path)
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def notification_action(self, nid: int, _key: str) -> bool:
        """True if it was one of ours: open that conversation in OmniHook."""
        if nid in self._saved:
            self._open_saved(self._saved.pop(nid), _key)
            return True
        entry = self._notes.pop(nid, None)
        if entry is None:
            return False
        note, sender = entry
        logger.info("Messages: notification clicked")
        if self.host:
            self.host.show_full()
            self.host.navigate("messages")
        try:
            note.click()                       # Google's page opens the conversation
        except RuntimeError:                   # its notification is gone
            pass
        # In case Google's page no longer answers that click: open the
        # conversation from the list by the sender's name.
        QTimer.singleShot(600, lambda: self.open_conversation(sender))
        return True

    def open_latest(self):
        """The newest text we showed a banner for (or just Messages): what the
        compact window's "New message" chip opens."""
        if self._notes:
            self.notification_action(next(reversed(self._notes)), "default")
            return
        if self.host:
            self.host.show_full()
            self.host.navigate("messages")

    def open_conversation(self, name: str):
        if self.page is None or not name:
            return
        self.page.runJavaScript(_OPEN_JS % repr(name), 0,
                                lambda r: logger.info("Messages: conversation %s",
                                                      "opened" if r else "not found in the list"))

    # ── call the person you're texting ───────────────────────────────────────
    def _read_peer(self):
        if self.page is None:
            return
        self._in_conv = in_conversation(self.page.url().path())
        self._update_mic()
        if not self._in_conv:
            self._peer_tries = 0
            self._set_peer("")
            return
        self.page.runJavaScript(_HEADER_JS, 0, self._got_peer)

    def _got_peer(self, result):
        name = str(result or "")
        tries = getattr(self, "_peer_tries", 0)
        if not name and tries < 4:             # the header can render a moment later
            self._peer_tries = tries + 1
            self._peer_timer.start()
            return
        self._peer_tries = 0
        self._set_peer(name)

    def _set_peer(self, name: str):
        self._peer = name
        number, who = self.number_for(name)
        self.call_btn.setVisible(bool(number))
        if number:
            self.call_btn.setText(f"Call {who}")
            self.call_btn.setToolTip(f"Call {who} from your phone")
            self.call_btn.number = number

    def number_for(self, name: str) -> tuple[str, str]:
        """(number to dial, how to say who) for a conversation name, or ("", "")."""
        name = (name or "").strip()
        if not name:
            return "", ""
        digits = re.sub(r"\D", "", name)
        if len(digits) >= 7 and len(digits) >= len(name.replace(" ", "")) - 4:
            return name, name                          # a number: dial it as shown
        from core.services.suggest import preferred_number
        key = name.casefold()
        for c in self.ctx.contacts.all():
            names = {(c.display_name or "").casefold(), (c.custom_name or "").casefold()}
            if key in names:
                number = preferred_number(c, self.ctx.state.region)
                if number:
                    return number, (c.custom_name or c.display_name).split()[0]
        return "", ""

    def _call_peer(self):
        number = getattr(self.call_btn, "number", "")
        if number:
            self.ctx.dial(number)

    # ── menu ─────────────────────────────────────────────────────────────────
    def _menu(self):
        m = QMenu(self)
        m.addAction("Reload", lambda: self.view and self.view.reload())
        m.addAction("Open in web browser", lambda: QDesktopServices.openUrl(QUrl(HOME)))
        m.addSeparator()
        m.addAction("Turn off Messages…", self.turn_off)
        m.exec(self.more.mapToGlobal(self.more.rect().bottomLeft()))

    def turn_off(self, confirm: bool = True):
        """Sign out here: remove the stored pairing and stop loading at start."""
        if confirm:
            from PyQt6.QtWidgets import QMessageBox
            r = QMessageBox.question(
                self, "Turn off Messages",
                "Sign out of Google Messages in OmniHook and remove its pairing from this "
                "computer? Your messages stay on your phone. To pair again later, choose "
                "Set up Messages.\n\nAlso remove this computer under Device pairing in "
                "Google Messages on your phone.")
            if r != QMessageBox.StandardButton.Yes:
                return
        save_pref("messages_enabled", False)
        self.ctx.state.set("messages_on", False)
        if self.view is not None:
            self.view.setPage(None)
            self.body.removeWidget(self.view)
            self.view.deleteLater()
            self.page.deleteLater()
            self.view = self.page = None
        self.profile = None
        self._ready_poll.stop()
        self._unread_poll.stop()
        self.loading.hide()
        self.intro.show()
        self.more.hide()
        self.call_btn.hide()
        self._in_conv = False
        self._update_mic()
        self.ctx.state.set("unread_messages", 0)
        # The profile's files are released once Chromium lets go of them.
        QTimer.singleShot(1500, lambda: shutil.rmtree(PROFILE_DIR, ignore_errors=True))
        logger.info("Messages: turned off and pairing removed")
