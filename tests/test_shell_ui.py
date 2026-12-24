"""New interface (ui/shell): behaviour tests, rendered off-screen."""
import time

import pytest
from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from contacts.models import Contact
from contacts.store import ContactStore
from core.config import Config
from core.services import audio_devices as ad
from core.state import AppState, CallInfo, CallPhase, Connection, PhoneStatus


class FakeNotifier(QObject):
    action = pyqtSignal(int, str)
    closed = pyqtSignal(int)

    def __init__(self, *a, **k):
        super().__init__()
        self.sent, self.closed_ids = [], []
        self.available = True

    def notify(self, summary, body="", actions=None, **kw):
        self.sent.append((summary, body, actions or [], kw))
        return len(self.sent)

    def close(self, nid):
        self.closed_ids.append(nid)


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def shell(qapp, tmp_path, monkeypatch):
    import logging
    import ui.shell.main_window as mw
    import ui.design.theme as th
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setattr(mw, "DesktopNotifier", FakeNotifier)
    monkeypatch.setattr(mw.ShellWindow, "WATCH_AUDIO", False)
    monkeypatch.setattr(mw.ShellWindow, "ENABLE_INTELLIGENCE", False)
    monkeypatch.setattr(th, "_gnome_accent", lambda: "#3584e4")
    monkeypatch.setattr(ad, "list_outputs", lambda *a, **k: [ad.AudioDevice("", "System default"),
                                                             ad.AudioDevice("spk", "Studio Display Speakers")])
    monkeypatch.setattr(ad, "list_inputs", lambda *a, **k: [ad.AudioDevice("", "System default"),
                                                            ad.AudioDevice("mic", "Studio Display Microphone")])
    monkeypatch.setattr(ad, "play_test_tone", lambda *a, **k: None)
    from PyQt6.QtCore import QSettings
    QSettings("HandsFree", "HandsFree").clear()

    store = ContactStore(tmp_path / "c.db")
    for i, (name, num) in enumerate([("Alice Anders", "+13305550101"), ("Bob Chen", "+12165550123"),
                                     ("Elena Petrova", "+359888123456")]):
        store.upsert_contact(Contact(phone_uid=f"u{i}", display_name=name, phone_number=num))
    store.log_call("missed", "+13305550101", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    cfg = Config()
    cfg.dial.region = "US"
    cfg.ui.theme_mode = "light"
    st = AppState()
    st.region = "US"
    w = mw.ShellWindow(store, st, cfg)
    w.resize(1000, 680)
    w.show()
    qapp.processEvents()
    rec = {}
    for sig in ("dial_requested", "hangup_requested", "mute_requested", "dtmf_requested",
                "answer_requested", "decline_requested", "connect_requested", "region_changed",
                "echo_cancel_changed", "audio_output_changed", "volume_changed", "sync_requested",
                "ui_option_changed"):
        rec[sig] = []
        getattr(w, sig).connect(lambda *a, s=sig: rec[s].append(a))
    yield w, st, store, rec
    logging.getLogger().removeHandler(w.log_handler)
    w.close()
    w.deleteLater()
    store.close()


def connect(st):
    st.set("devices", [{"path": "/dev/p", "name": "Pixel 10 Pro", "address": "30:E0"}])
    st.set("device_name", "Pixel 10 Pro")
    st.set("device_path", "/dev/p")
    st.set("connection", Connection.CONNECTED)


# ── Navigation ───────────────────────────────────────────────────────────────

def test_sidebar_navigates_all_pages(shell):
    w, st, *_ = shell
    for key, btn in w.sidebar.buttons.items():
        btn.click()
        assert w.stack.currentWidget() is w.pages[key]
        assert btn.isChecked()


def test_keyboard_shortcuts_navigate(shell, qapp):
    w, *_ = shell
    w.activateWindow()
    QTest.keyClick(w, Qt.Key.Key_3, Qt.KeyboardModifier.ControlModifier)
    assert w.stack.currentWidget() is w.pages["recents"]


def test_compact_sidebar_on_narrow_window(shell, qapp):
    w, *_ = shell
    w.resize(600, 600)
    qapp.processEvents()
    assert w.sidebar.width() < 100
    w.resize(1000, 600)
    qapp.processEvents()
    assert w.sidebar.width() > 200


# ── Contacts: search and click-to-call ───────────────────────────────────────

def _items(page):
    return [r for r in page.list.model_.rows() if r["kind"] == "item"]


def test_contacts_listed_with_headers(shell):
    w, *_ = shell
    rows = w.pages["contacts"].list.model_.rows()
    assert [r["title"] for r in rows if r["kind"] == "header"] == ["A", "B", "E"]
    assert _items(w.pages["contacts"])[0]["subtitle"] == "(330) 555-0101"


@pytest.mark.parametrize("q,names", [("bob", ["Bob Chen"]), ("216 555", ["Bob Chen"]),
                                     ("+359", ["Elena Petrova"]), ("zzz", [])])
def test_contact_search(shell, qapp, q, names):
    w, *_ = shell
    page = w.pages["contacts"]
    page.search.setText(q)
    page._apply_filter()
    assert [r["title"] for r in _items(page)] == names


def test_enter_in_search_calls_first_match(shell):
    w, st, store, rec = shell
    page = w.pages["contacts"]
    page.search.setText("bob")
    page._apply_filter()
    page.search.returnPressed.emit()
    assert rec["dial_requested"] == [("+12165550123",)]


def test_call_button_on_row_dials(shell):
    w, st, store, rec = shell
    row = _items(w.pages["contacts"])[0]
    w.pages["contacts"].list.delegate.call_clicked.emit(row)
    assert rec["dial_requested"] == [("+13305550101",)]


def test_selecting_contact_opens_detail_and_favorite_persists(shell, qapp):
    w, st, store, rec = shell
    w.navigate("contacts")
    page = w.pages["contacts"]
    page.list.setCurrentIndex(page.list.model_.index(1))
    qapp.processEvents()
    assert page.detail.isVisible()
    assert page.detail.contact.display_name == "Alice Anders"
    page.detail._fav.click()
    assert store.get_contact_by_id(page.detail.contact.id).is_favorite
    assert len(w.pages["favorites"]._flow._items) == 1
    page.detail._call.click()
    assert rec["dial_requested"][-1] == ("+13305550101",)


# ── Recents ──────────────────────────────────────────────────────────────────

def test_recents_shows_missed_and_clears_badge(shell, qapp):
    w, st, *_ = shell
    st.set("missed_calls", 1)
    assert w.sidebar.buttons["recents"]._badge.isVisibleTo(w.sidebar.buttons["recents"])
    w.navigate("recents")
    qapp.processEvents()
    items = _items(w.pages["recents"])
    assert items[0]["title"] == "Alice Anders" and items[0]["title_role"] == "danger"
    assert st.missed_calls == 0


def test_favorite_numbers_store(tmp_path):
    from contacts.store import ContactStore
    store = ContactStore(tmp_path / "f.db")
    store.set_favorite_number("(330) 555-0177", True)
    assert store.is_favorite_number("+1 330-555-0177")         # same number, other format
    assert store.favorite_numbers() == ["(330) 555-0177"]
    store.set_favorite_number("+13305550177", True)              # no duplicate
    assert len(store.favorite_numbers()) == 1
    store.set_favorite_number("3305550177", False)
    assert store.favorite_numbers() == [] and not store.is_favorite_number("")


def test_recents_star_and_add_for_a_number_that_isnt_a_contact(shell, qapp):
    w, st, store, rec = shell
    store.log_call("incoming", "+13305550177", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    st.calls_changed.emit()
    w.navigate("recents")
    qapp.processEvents()
    page = w.pages["recents"]
    row = next(r for r in _items(page) if r["number"] == "+13305550177")
    assert row["star"] is False and row["add"] is True
    known = next(r for r in _items(page) if r["title"] == "Alice Anders")
    assert known["add"] is False and known["star"] is not None

    page.list.delegate.star_clicked.emit(row)                    # star it
    assert store.is_favorite_number("+13305550177")
    qapp.processEvents()
    row = next(r for r in _items(page) if r["number"] == "+13305550177")
    assert row["star"] is True

    w.navigate("favorites")
    qapp.processEvents()
    fav = w.pages["favorites"]
    from ui.shell.pages.favorites import FavoriteCard
    cards = [fav._flow.itemAt(i).widget() for i in range(fav._flow.count())]
    number_cards = [c for c in cards if isinstance(c, FavoriteCard) and c.contact is None]
    assert [c.number for c in number_cards] == ["+13305550177"]
    assert number_cards[0].add_btn.text() == "Add to contacts"

    # Added as a contact: the favorite moves to the contact, shown once.
    w.ctx.contacts.add("Sam Sample", "330-555-0177")
    qapp.processEvents()
    cards = [fav._flow.itemAt(i).widget() for i in range(fav._flow.count())]
    names = [c.contact.effective_name for c in cards if c.contact]
    assert "Sam Sample" in names and not [c for c in cards if c.contact is None]
    assert not store.is_favorite_number("+13305550177")


def test_phone_link_fills_the_dialer(shell, qapp, monkeypatch):
    w, st, store, rec = shell
    w.navigate("recents")
    w.prefill_dialer("+13305550100")
    qapp.processEvents()
    assert "".join(ch for ch in w.pages["dialer"].field.text() if ch.isdigit()) == "13305550100"
    assert w.stack.currentWidget() is w.pages["dialer"]
    assert not rec.get("dial_requested")                 # filled in, not dialled


def test_settings_phone_links_row(shell, qapp, monkeypatch):
    from core.services import tel
    w, *_ = shell
    page = w.pages["settings"]
    monkeypatch.setattr(tel, "is_default", lambda run=None: False)
    page._show_links()
    assert page._links_btn.isVisibleTo(page) and "may ask once" in page._links_note.text()
    made = []
    monkeypatch.setattr(tel, "make_default", lambda run=None: made.append(1) or True)
    monkeypatch.setattr(tel, "is_default", lambda run=None: bool(made))
    page._links_btn.click()
    assert made and not page._links_row.isVisibleTo(page) and not page._links_note.isVisibleTo(page)


def test_settings_click_to_dial_row(shell, qapp, monkeypatch):
    from core.services import gnome_dial as g
    w, *_ = shell
    page = w.pages["settings"]
    state = {"st": g.OFF}
    monkeypatch.setattr(g, "status", lambda *a, **k: state["st"])
    monkeypatch.setattr(g, "extensions_app", lambda: "org.gnome.Shell.Extensions.desktop")
    monkeypatch.setattr(g, "install", lambda *a, **k: state.update(st=g.NEEDS_LOGIN) or g.NEEDS_LOGIN)
    monkeypatch.setattr(g, "enable", lambda *a, **k: state.update(st=g.ON) or g.ON)
    monkeypatch.setattr(g, "remove", lambda *a, **k: state.update(st=g.OFF) or g.OFF)
    vis = lambda b: b.isVisibleTo(page)

    page._show_dial_ext()                                         # not installed
    assert page._dial_on.text() == "Install" and vis(page._dial_on)
    assert not vis(page._dial_open) and not vis(page._dial_btn) and not vis(page._dial_logout)
    assert "Not installed" in page._dial_note.text()

    page._dial_on.click()                                         # installed, needs a login
    assert vis(page._dial_logout) and vis(page._dial_btn) and not vis(page._dial_on)
    assert "Log out and back in to finish" in page._dial_note.text()

    state["st"] = g.ON                                            # after logging back in
    page._show_dial_ext()
    assert "Enabled" in page._dial_note.text() and vis(page._dial_open)
    from ui.shell.widgets import palette
    assert f"color:{palette().success}" in page._dial_note.text()   # "Enabled" in green
    assert not vis(page._dial_on) and not vis(page._dial_logout)

    state["st"] = g.DISABLED                                      # switched off in GNOME Extensions
    page._dial_poll.timeout.emit()
    assert "Disabled" in page._dial_note.text() and page._dial_on.text() == "Enable"
    page._dial_on.click()
    assert "Enabled" in page._dial_note.text()

    page._dial_btn.click()                                        # Remove
    assert "Not installed" in page._dial_note.text()
    state["st"] = g.UNAVAILABLE
    page._show_dial_ext()
    assert not vis(page._dial_row)


# ── Dialer ───────────────────────────────────────────────────────────────────

def test_dialer_formats_and_calls(shell, qapp):
    w, st, store, rec = shell
    connect(st)
    d = w.pages["dialer"]
    for ch in "13305550101":
        d.keypad.digit.emit(ch)
    assert d.field.text() == "1 (330) 555-0101"
    assert "Will dial +1 330-555-0101" in d.entry.preview.text()
    assert d.suggestions.items[0].name == "Alice Anders"
    assert d.call_btn.isEnabled()
    d.call_btn.click()
    assert rec["dial_requested"] == [("13305550101",)]
    assert d.field.text() == ""


def test_dialer_emergency_hint_and_disabled_when_disconnected(shell):
    w, st, *_ = shell
    d = w.pages["dialer"]
    d.set_number("911")
    assert "Emergency" in d.entry.preview.text()
    assert not d.call_btn.isEnabled()
    assert "Connect your phone" in d.call_btn.toolTip()
    assert "Connect your phone" in d.status.text()


# ── Calls ────────────────────────────────────────────────────────────────────

def active_call(st, **kw):
    st.set("call", CallInfo(phase=CallPhase.ACTIVE, number="+13305550101", name="Alice Anders",
                            contact_id=1, direction="outgoing", started_at=time.monotonic() - 65, **kw))


def test_call_view_shown_with_duration_and_codec(shell, qapp):
    w, st, *_ = shell
    connect(st)
    st.set("audio_link", {"codec": "mSBC", "sample_rate": 16000, "running": True})
    active_call(st)
    qapp.processEvents()
    cv = w.call_view
    assert w.stack.currentWidget() is cv
    assert cv._name.text() == "Alice Anders"
    assert cv._timer_lbl.text() == "01:05"
    assert cv._codec.text() == "HD voice · mSBC 16 kHz"


def test_call_controls_emit_commands(shell, qapp):
    w, st, store, rec = shell
    active_call(st)
    cv = w.call_view
    cv.mute.btn.click()
    assert rec["mute_requested"] == [(True,)]
    cv.keypad.digit.emit("5")
    assert rec["dtmf_requested"] == [("5",)]
    assert cv.keys.btn.isChecked()
    cv._end.click()
    assert rec["hangup_requested"] == [()]


def test_dtmf_keyboard_only_on_call_view(shell, qapp):
    w, st, store, rec = shell
    w.activateWindow()
    QTest.keyClick(w, Qt.Key.Key_7)
    assert rec["dtmf_requested"] == []
    active_call(st)
    qapp.processEvents()
    QTest.keyClick(w, Qt.Key.Key_7)
    assert rec["dtmf_requested"] == [("7",)]


def test_incoming_answer_and_decline(shell, qapp):
    w, st, store, rec = shell
    st.set("call", CallInfo(phase=CallPhase.INCOMING, number="+12165550123", name="Bob Chen",
                            direction="incoming"))
    w.present_call()
    cv = w.call_view
    assert cv._answer_box.isVisibleTo(cv) and not cv._end.isVisibleTo(cv)
    cv._answer.click()
    cv._decline.click()
    assert rec["answer_requested"] == [()] and rec["decline_requested"] == [()]


def test_incoming_notification_actions(shell, qapp):
    from ui.shell.incoming import IncomingCallWindow
    w, st, store, rec = shell
    connect(st)
    pop = IncomingCallWindow(number="+12165550123", contact=None, timeout_seconds=30)
    answered = []
    pop.answered.connect(lambda: answered.append(1))
    pop.show()
    summary, body, actions, kw = w.notifier.sent[-1]
    assert summary == "Incoming call — (216) 555-0123"
    assert ("answer", "Answer") in actions and kw.get("urgency") == 2
    w.notifier.action.emit(pop._nid or len(w.notifier.sent), "answer")
    assert answered == [1]
    assert w.notifier.closed_ids


def test_incoming_quiet_in_do_not_disturb(shell, qapp):
    from ui.shell.incoming import IncomingCallWindow
    w, st, store, rec = shell
    connect(st)
    w.hide()
    w.compact.hide()
    pop = IncomingCallWindow(number="+12165550123", contact=None, timeout_seconds=30)
    pop.quiet = True
    pop.show()
    assert not w.isVisible() and not w.compact.isVisible()   # no window pops up
    summary, body, actions, kw = w.notifier.sent[-1]
    assert kw.get("urgency") == 1 and ("answer", "Answer") in actions   # still answerable
    pop.close()


def test_call_end_returns_to_previous_page(shell, qapp):
    w, st, *_ = shell
    w.navigate("favorites")
    active_call(st)
    assert w.stack.currentWidget() is w.call_view
    st.set("call", CallInfo())
    w._end_timer.timeout.emit()
    assert w.stack.currentWidget() is w.pages["favorites"]


def test_missed_call_notification_has_call_back(shell):
    w, st, store, rec = shell
    st.set("call", CallInfo(phase=CallPhase.INCOMING, number="+12165550123", name="Bob Chen"))
    st.set("missed_calls", 1)
    summary, _b, actions, _k = w.notifier.sent[-1]
    assert summary == "Missed call — Bob Chen" and ("callback", "Call back") in actions
    w.notifier.action.emit(w._missed_nid, "callback")
    assert rec["dial_requested"] == [("+12165550123",)]


# ── Sidebar status ───────────────────────────────────────────────────────────

def test_device_card_shows_status_battery_signal(shell):
    w, st, *_ = shell
    card = w.sidebar.card
    assert card.status.text() == "Not connected"
    connect(st)
    st.set("codec", 2)
    st.set("phone", PhoneStatus(battery=4, signal=2))
    assert card.status.text() == "Connected"          # capability not reported yet
    from core.state import PhoneFeatures
    st.set("features", PhoneFeatures(known=True, hd_voice=True))
    assert card.status.text() == "Connected · HD capable"
    assert "HD" in card.status.text() and card.status.sizeHint().width() <= card.status.width() + 1
    assert card.battery._level == 4 and card.signal._level == 2
    st.set("connection", Connection.BT_OFF)
    assert card.status.text() == "Bluetooth is off"
    assert card.battery.isHidden()


# ── Settings ─────────────────────────────────────────────────────────────────

def test_settings_commands(shell, qapp):
    w, st, store, rec = shell
    connect(st)
    s = w.pages["settings"]
    w.navigate("settings")
    qapp.processEvents()
    s._region.setCurrentIndex(s._region.findData("CA"))
    s._region.activated.emit(s._region.currentIndex())
    assert rec["region_changed"] == [("CA",)]
    s._ec.click()
    assert rec["echo_cancel_changed"] == [(False,)]
    s._out.setCurrentIndex(1)
    s._out.activated.emit(1)
    assert rec["audio_output_changed"] == [("spk",)]
    s._vol.setValue(42)
    assert rec["volume_changed"][-1] == (42,)
    s._connect.click()
    assert s._connect.text() == "Disconnect"


def test_theme_switch_dark_and_back(shell, qapp):
    w, st, store, rec = shell
    w.command("theme_mode", "dark")
    assert w.theme.palette.dark
    assert rec["ui_option_changed"][-1] == ("theme_mode", "dark")
    w.command("theme_mode", "light")
    assert not w.theme.palette.dark


def test_close_hides_to_tray_when_available(shell, monkeypatch):
    from PyQt6.QtWidgets import QSystemTrayIcon
    w, *_ = shell
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True))
    w.close()
    assert not w.isVisible()


# ── Controller adapter surface ───────────────────────────────────────────────

def test_shell_window_has_controller_interface():
    """What core/app.py calls on the window."""
    from ui.shell.main_window import ShellWindow
    used = ["apply_theme", "on_connecting", "on_connected", "on_disconnected", "on_bt_powered",
            "on_sync_started", "on_sync_done", "set_devices", "on_dialling", "on_call_active",
            "on_call_ended", "add_missed_call", "clear_missed_calls", "set_muted",
            "set_audio_selection", "refresh_call_log", "refresh_contacts"]
    for name in used:
        assert callable(getattr(ShellWindow, name)), name
    for sig in ("dial_requested", "sync_requested", "connect_requested", "disconnect_requested",
                "bt_power_on_requested", "bt_power_off_requested", "audio_output_changed",
                "audio_input_changed", "volume_changed", "ring_volume_changed",
                "mic_sensitivity_changed", "theme_changed", "hangup_requested", "mute_requested",
                "dtmf_requested", "mute_btn_clicked"):
        assert hasattr(ShellWindow, sig), sig


def test_dialer_accepts_vanity_number(shell, qapp):
    w, st, store, rec = shell
    connect(st)
    d = w.pages["dialer"]
    d.field.setText("1-800-go-cisco")
    d.field.textEdited.emit("1-800-go-cisco")
    assert d.field.text() == "1-800-GO-CISCO"
    assert d.entry.preview.text() == "Will dial +1 800-462-4726"
    d.call_btn.click()
    assert rec["dial_requested"] == [("1-800-GO-CISCO",)]


def test_dialer_typed_letters_from_keyboard(shell, qapp):
    w, st, *_ = shell
    d = w.pages["dialer"]
    w.navigate("dialer")
    d.set_number("1800")
    d.setFocus()
    d.field.clearFocus()
    QTest.keyClicks(d, "g")              # page has focus: key goes to the number
    assert d.entry.raw() == "1800G"
    d.field.setText(d.field.text() + "o")  # field now has focus: typing edits it
    d.field.textEdited.emit(d.field.text())
    assert d.entry.raw() == "1800GO" and d.field.text() == "1800GO"


# ── Refinement: number entry, call button, suggestions ───────────────────────

def test_number_entry_paste_extension_and_region_detection(shell, qapp):
    w, st, *_ = shell
    connect(st)
    d = w.pages["dialer"]
    e = d.entry
    QApplication.clipboard().setText("+44 20 7946 0958 ext 22")
    e.field.setFocus()
    e.field.paste()
    assert e.raw() == "+44 20 7946 0958 ext 22"
    assert "Will dial +44 20 7946 0958, then extension 22 when you press Send" == e.preview.text()
    assert e.region.text() == "GB +44"                  # shows the typed country, not US
    assert e.region.property("detected") is True
    e.clear()
    assert e.region.text() == "US +1" and e.raw() == ""


def test_call_button_states_and_reasons(shell):
    w, st, *_ = shell
    d = w.pages["dialer"]
    b = d.call_btn
    assert not b.isEnabled() and "Connect your phone" in b.toolTip()
    assert not b.icon().isNull()                          # handset visible when disabled
    d.set_number("3305550101")
    assert not b.isEnabled() and "Connect your phone" in b.toolTip()
    connect(st)
    assert b.isEnabled() and b.toolTip() == "Call (330) 555-0101 (Enter)"
    from core.state import Connection
    st.set("connection", Connection.BT_OFF)
    assert not b.isEnabled() and b.toolTip() == "Bluetooth is off"


def test_name_query_enter_picks_then_calls(shell, qapp):
    w, st, store, rec = shell
    connect(st)
    d = w.pages["dialer"]
    d.entry.field.setText("elena")
    d.entry.field.textEdited.emit("elena")
    assert not d.call_btn.isEnabled()
    assert d.entry.preview.text() == "Press Enter to choose Elena Petrova"
    d.entry.submitted.emit()
    assert rec["dial_requested"] == []
    assert d.entry.raw() == "+359888123456"
    d.entry.submitted.emit()
    assert rec["dial_requested"] == [("+359888123456",)]


def test_suggestion_quick_call(shell):
    w, st, store, rec = shell
    connect(st)
    d = w.pages["dialer"]
    d.set_number("216")
    [s] = d.suggestions.items
    d.suggestions.call.emit(s)
    assert rec["dial_requested"] == [("+12165550123",)]


def test_suggestions_beside_keypad_when_wide_below_when_narrow(shell, qapp):
    w, st, *_ = shell
    w.navigate("dialer")
    d = w.pages["dialer"]
    w.resize(1100, 720)
    qapp.processEvents()
    assert d._wide and d.suggestions.parent() is not d.column
    w.resize(620, 620)
    qapp.processEvents()
    assert not d._wide
    assert d.keypad.key_size < 64              # shrinks to fit the shorter window


def test_voice_result_needs_confirmation(shell, qapp):
    from PyQt6.QtCore import QObject, pyqtSignal
    from core.intelligence import DialIntent, VoiceState, registry

    class Fake(QObject):
        state_changed = pyqtSignal(object)
        intent = pyqtSignal(object)
        def available(self): return True
        def start(self): self.state_changed.emit(VoiceState.LISTENING)
        def cancel(self): pass

    w, st, store, rec = shell
    connect(st)
    d = w.pages["dialer"]
    assert d.entry.voice.isHidden()                      # no provider → no control
    fake = Fake()
    registry.set_voice_provider(fake)
    try:
        assert not d.entry.voice.isHidden()
        d.entry.voice.click()
        assert d.entry.voice.state == VoiceState.LISTENING
        fake.intent.emit(DialIntent(number="18004624726"))
        assert d.call_btn.text() == "Confirm call"
        d.entry.submitted.emit()                         # Enter does not dial voice results
        assert rec["dial_requested"] == []
        d.call_btn.click()
        assert rec["dial_requested"] == [("18004624726",)]
    finally:
        registry.clear()


def test_intel_panel_hidden_until_registered(shell, qapp):
    from PyQt6.QtWidgets import QLabel
    from core.intelligence import CallPanel, registry
    w, *_ = shell
    assert w.call_view.intel.isHidden()
    registry.add_call_panel(CallPanel("ivr", "Smart IVR", factory=lambda ctx: QLabel("menu")))
    try:
        assert not w.call_view.intel.isHidden()
        assert w.call_view.intel.tabs.tabText(0) == "Smart IVR"
    finally:
        registry.clear()
    assert w.call_view.intel.isHidden()


# ── Refinement: hold, extension, device page ─────────────────────────────────

def test_hold_button_only_when_supported(shell, qapp):
    from core.state import PhoneFeatures
    w, st, store, rec = shell
    rec["hold"] = []
    w.hold_requested.connect(lambda: rec["hold"].append(1))
    active_call(st)
    hold = w.call_view.controls.hold
    assert hold.isHidden()
    st.set("features", PhoneFeatures(known=True, hold=True))
    assert not hold.isHidden()
    hold.btn.click()
    assert rec["hold"] == [1] and not hold.btn.isChecked()   # waits for the phone
    st.update("call", held=True)
    assert hold.btn.isChecked() and hold.caption.text() == "Resume"
    assert w.call_view._status.text() == "On hold"


def test_send_extension_button(shell):
    w, st, store, rec = shell
    rec["ext"] = []
    w.send_extension_requested.connect(lambda: rec["ext"].append(1))
    active_call(st, extension="42", extension_mode="wait")
    btn = w.call_view.controls.ext_btn
    assert not btn.isHidden() and btn.text() == "Send extension 42"
    btn.click()
    assert rec["ext"] == [1]


def test_device_page_unknowns_and_capability(shell, qapp):
    from core.state import PhoneFeatures, PhoneStatus
    w, st, *_ = shell
    w.sidebar.card.details_clicked.emit()
    page = w.pages["device"]
    assert w.stack.currentWidget() is page
    connect(st)
    st.set("device_path", "/org/bluez/hci0/dev_0A_1B_2C_3D_4E_5F")
    st.set("phone", PhoneStatus(battery=2, signal=5))
    vals = dict(page.status.items())
    assert vals["Battery"] == "About 40% (2 of 5)" and vals["Charging"] == "Unknown"
    assert dict(page.conn.items())["Bluetooth address"] == "0A:1B:2C:3D:4E:5F"
    assert dict(page.conn.items())["HD voice"] == "Unknown"
    st.set("features", PhoneFeatures(known=True, hd_voice=True, hold=True))
    assert dict(page.conn.items())["HD voice"] == "Supported (mSBC wideband)"
    assert dict(page.audio.items())["Codec"] == "Only known during a call"
    active_call(st)
    st.set("audio_link", {"codec": "mSBC", "sample_rate": 16000, "running": True})
    assert dict(page.audio.items())["Sample rate"] == "16 kHz"
    assert not page.reconnect.isEnabled()                     # not during a call


# ── Refinement: compact mode, start page, tray ───────────────────────────────

def test_compact_mode_switch_keeps_call(shell, qapp):
    w, st, store, rec = shell
    connect(st)
    active_call(st)
    before = st.call
    w.command("compact")
    qapp.processEvents()
    assert w.mode == "compact" and w.compact.isVisible() and not w.isVisible()
    assert w.compact.stack.currentWidget() is w.compact._call_page
    w.command("full")
    qapp.processEvents()
    assert w.isVisible() and not w.compact.isVisible()
    assert w.stack.currentWidget() is w.call_view      # back to the call, not the last page
    assert st.call == before
    assert rec["hangup_requested"] == [] and rec["dial_requested"] == []
    w.compact.controls.mute.btn.click()
    assert rec["mute_requested"] == [(True,)]


def test_compact_dialer_uses_shared_state(shell, qapp):
    w, st, store, rec = shell
    connect(st)
    w.show_compact()
    c = w.compact
    for ch in "2165550123":
        c.keypad.digit.emit(ch)
    assert c.call_btn.isEnabled()
    c.call_btn.click()
    assert rec["dial_requested"] == [("2165550123",)]
    c.close()
    w.show_full()


def test_compact_on_call_returns_afterwards(shell, qapp):
    w, st, *_ = shell
    w.cfg.ui.compact_on_call = True
    connect(st)
    active_call(st)
    assert w.mode == "compact"
    st.set("call", CallInfo())
    QTest.qWait(1700)
    assert w.mode == "full"


@pytest.mark.parametrize("page", ["dialer", "favorites", "messages"])
def test_start_page_setting(qapp, tmp_path, monkeypatch, page):
    import ui.shell.main_window as mw
    monkeypatch.setattr(mw, "DesktopNotifier", FakeNotifier)
    monkeypatch.setattr(mw.ShellWindow, "WATCH_AUDIO", False)
    store = ContactStore(tmp_path / "c.db")
    cfg = Config()
    cfg.ui.start_page = page
    w = mw.ShellWindow(store, AppState(), cfg)
    import logging
    try:
        assert w.stack.currentWidget() is w.pages[page]
    finally:
        logging.getLogger().removeHandler(w.log_handler)
        w.deleteLater()
        store.close()


def test_tray_actions_follow_state(shell, qapp, monkeypatch):
    from ui.shell.tray import ShellTray
    w, st, store, rec = shell
    t = ShellTray()
    t.bind_state(st)
    t.bind_shell(w)
    assert not t._act_redial.isEnabled()
    assert not t._act_disconnect.isEnabled()
    assert t._act_answer.isHidden() if hasattr(t._act_answer, "isHidden") else not t._act_answer.isVisible()
    connect(st)
    store.log_call("outgoing", "+12165550123", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    st.set("last_dialled", "+12165550123")
    assert t._act_redial.isEnabled() and t._act_redial.text() == "Redial +12165550123"
    t._act_redial.trigger()
    assert rec["dial_requested"] == [("+12165550123",)]
    st.set("call", CallInfo(phase=CallPhase.INCOMING, number="+12165550123", name="Bob Chen"))
    assert t._act_answer.isVisible() and t._act_answer.text() == "Answer Bob Chen"
    t._act_decline.trigger()
    assert rec["decline_requested"] == [()]
    assert not t._act_redial.isEnabled()
    active_call(st)
    assert t._act_hangup.isVisible() and t._act_hangup.text() == "End call with Alice Anders"
    t._act_compact.trigger()
    assert w.mode == "compact"
    t._tray.hide()


# ── multi-call ────────────────────────────────────────────────────────────────

def publish_calls(st, *rows, caps=None):
    """What CallManager publishes after a CLCC reply (rows: '+CLCC: …')."""
    from telephony.capabilities import Capabilities, available_operations
    from telephony.model import parse_clcc_lines
    from telephony.registry import CallRegistry
    caps = caps or Capabilities.from_handshake(879, ["0", "1", "2", "3"])
    reg = CallRegistry(lambda n: {"+13305550101": ("Alice Anders", 1)}.get(n, ("", None)))
    reg.reconcile(parse_clcc_lines(list(rows)), 0.0)
    st.set("capabilities", caps)
    st.set("calls", reg.calls)
    st.set("call_ops", available_operations(caps, reg.calls))
    return reg


def test_waiting_call_banner_and_ops(shell, qapp):
    w, st, store, rec = shell
    rec["op"] = []
    w.call_op_requested.connect(lambda k: rec["op"].append(k))
    active_call(st)
    publish_calls(st, '+CLCC: 1,0,0,0,0,"+12165550123",145', '+CLCC: 2,1,5,0,0,"+13305550101",145')
    panel = w.call_view.calls_panel
    qapp.processEvents()
    assert panel.isVisible() and panel.waiting.isVisible()
    assert "Alice Anders" in panel.waiting.name.text()
    labels = [panel.waiting.btns.itemAt(i).widget().text() for i in range(panel.waiting.btns.count())
              if panel.waiting.btns.itemAt(i).widget()]
    assert labels == ["Hold and answer", "End and answer", "Decline"]
    panel.waiting.btns.itemAt(0).widget().click()
    assert rec["op"] == ["hold_answer"]
    # pending: everything disabled, nothing changed locally
    st.set("pending_op", "hold_answer")
    qapp.processEvents()
    assert not panel.waiting.btns.itemAt(0).widget().isEnabled()
    assert panel.status.text() == "Waiting for your phone…"
    assert len(st.calls) == 2


def test_active_and_held_panel_swap_merge(shell, qapp):
    w, st, store, rec = shell
    rec["op"] = []
    w.call_op_requested.connect(lambda k: rec["op"].append(k))
    active_call(st)
    publish_calls(st, '+CLCC: 1,0,1,0,0,"+12165550123",145', '+CLCC: 2,0,0,0,0,"+13305550101",145')
    panel = w.call_view.calls_panel
    qapp.processEvents()
    assert not panel.waiting.isVisible()
    assert [r.name.text() for r in panel.rows if r.isVisible()] == ["(216) 555-0123", "Alice Anders"]
    assert panel.rows[0].status.text().startswith("On hold")
    assert set(panel.op_buttons) == {"swap", "merge", "end_active", "end_held"}
    assert "transfer" not in panel.op_buttons                 # Pixel doesn't offer it
    panel.op_buttons["swap"].click()
    panel.op_buttons["merge"].click()
    assert rec["op"] == ["swap", "merge"]
    ctl = w.call_view.controls
    assert ctl.hold.isHidden() and ctl.add.isHidden()         # Swap replaces Hold
    assert not w.call_view._avatar.isVisible()


def test_end_held_needs_confirmation(shell, qapp, monkeypatch):
    from PyQt6.QtWidgets import QMessageBox
    w, st, store, rec = shell
    rec["op"] = []
    w.call_op_requested.connect(lambda k: rec["op"].append(k))
    active_call(st)
    publish_calls(st, '+CLCC: 1,0,1,0,0,"+12165550123",145', '+CLCC: 2,0,0,0,0,"+13305550101",145')
    answers = [QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Yes]
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: answers.pop(0))
    b = w.call_view.calls_panel.op_buttons["end_held"]
    b.click()
    assert rec["op"] == []
    b.click()
    assert rec["op"] == ["end_held"]


def test_decline_waiting_disabled_with_held_call_explains(shell, qapp):
    w, st, store, rec = shell
    active_call(st)
    publish_calls(st, '+CLCC: 1,0,0,0,0,"+12165550123",145', '+CLCC: 2,0,1,0,0,"+12165550999",145',
                  '+CLCC: 3,1,5,0,0,"+13305550101",145')
    panel = w.call_view.calls_panel
    qapp.processEvents()
    btns = {panel.waiting.btns.itemAt(i).widget().text(): panel.waiting.btns.itemAt(i).widget()
            for i in range(panel.waiting.btns.count()) if panel.waiting.btns.itemAt(i).widget()}
    assert not btns["Decline"].isEnabled()
    assert "would also end the held call" in panel.waiting.note.text()


def test_single_call_add_caller_and_hold_from_ops(shell, qapp, monkeypatch):
    import ui.shell.components.multicall as mc
    w, st, store, rec = shell
    rec["add"] = []
    w.add_call_requested.connect(lambda n: rec["add"].append(n))
    active_call(st)
    publish_calls(st, '+CLCC: 1,0,0,0,0,"+12165550123",145')
    ctl = w.call_view.controls
    assert not w.call_view.calls_panel.isVisible()
    assert not ctl.add.isHidden() and ctl.add.btn.isEnabled()
    assert not ctl.hold.isHidden() and ctl.hold.btn.isEnabled()

    class FakeDialog:
        def __init__(self, ctx, parent=None):
            self.number = "+13305550101"
        def exec(self):
            return True
    monkeypatch.setattr(mc, "AddCallDialog", FakeDialog)
    ctl.add.btn.click()
    assert rec["add"] == ["+13305550101"]


def test_add_call_dialog_picks_contact(shell, qapp):
    from ui.shell.components.multicall import AddCallDialog
    w, st, store, rec = shell
    st.set("connection", __import__("core.state", fromlist=["Connection"]).Connection.CONNECTED)
    d = AddCallDialog(w.ctx, w)
    d.entry.set_number("Ali", "typed")
    qapp.processEvents()
    assert d.suggestions.items and d.suggestions.items[0].name == "Alice Anders"
    d._submit()
    assert d.number == "+13305550101" and d.result() == 1
    d.deleteLater()


def test_compact_window_shows_calls_panel(shell, qapp):
    w, st, store, rec = shell
    active_call(st)
    w.command("compact")
    publish_calls(st, '+CLCC: 1,0,1,0,0,"+12165550123",145', '+CLCC: 2,0,0,0,0,"+13305550101",145')
    qapp.processEvents()
    assert w.compact.calls_panel.isVisible()
    assert "swap" in w.compact.calls_panel.op_buttons



def test_tray_multicall_actions(shell, qapp):
    from ui.shell.tray import ShellTray
    w, st, store, rec = shell
    rec["op"] = []
    w.call_op_requested.connect(lambda k: rec["op"].append(k))
    t = ShellTray()
    t.bind_state(st)
    t.bind_shell(w)
    connect(st)
    active_call(st)
    assert not any(a.isVisible() for a in t._call_ops.values())
    publish_calls(st, '+CLCC: 1,0,0,0,0,"+12165550123",145', '+CLCC: 2,1,5,0,0,"+13305550101",145')
    assert t._call_ops["hold_answer"].isVisible()
    assert t._call_ops["hold_answer"].text() == "Hold and answer Alice Anders"
    assert t._call_ops["decline_waiting"].text() == "Decline Alice Anders"
    assert not t._call_ops["swap"].isVisible()
    t._call_ops["hold_answer"].trigger()
    assert rec["op"] == ["hold_answer"]
    publish_calls(st, '+CLCC: 1,0,1,0,0,"+12165550123",145', '+CLCC: 2,1,0,0,0,"+13305550101",145')
    assert t._call_ops["swap"].isVisible() and t._call_ops["merge"].isVisible()
    assert t._act_hangup.text() == "End current call"
    t._tray.hide()


def test_conference_title(shell, qapp):
    w, st, store, rec = shell
    active_call(st)
    publish_calls(st, '+CLCC: 1,0,0,0,1,"+12165550123",145', '+CLCC: 2,1,0,0,1,"+13305550101",145')
    qapp.processEvents()
    assert w.call_view._name.text() == "Conference call"
    assert "Alice Anders" in w.call_view._number.text()
    assert w.call_view.calls_panel.header.text() == "Conference · 2 people"
    assert not w.call_view.controls.add.isHidden()        # add a third caller
    w.command("compact")
    assert w.compact.name.text() == "Conference call"
    publish_calls(st, '+CLCC: 1,0,0,0,0,"+13305550101",145')
    assert w.call_view._name.text() == "Alice Anders"


def test_voice_chip_visible_only_with_provider_and_empty_field(shell, qapp):
    from core.intelligence import VoiceState, registry
    from PyQt6.QtCore import QObject, pyqtSignal

    class Prov(QObject):
        state_changed = pyqtSignal(object)
        intent = pyqtSignal(object)
        started = 0

        def available(self):
            return True

        def start(self):
            Prov.started += 1
            self.state_changed.emit(VoiceState.LISTENING)

        def cancel(self):
            self.state_changed.emit(VoiceState.READY)

    w, st, store, rec = shell
    registry.set_voice_provider(None)                    # earlier tests may leave one
    qapp.processEvents()
    w.navigate("dialer")
    e = w.pages["dialer"].entry
    assert e.voice_chip.isHidden()
    p = Prov()
    registry.set_voice_provider(p)
    try:
        qapp.processEvents()
        assert not e.voice.isHidden() and not e.voice_chip.isHidden()
        assert e.voice_chip.text() == "Say a name or number"
        e.set_number("330")
        assert e.voice_chip.isHidden()                   # typing: chip goes away
        e.set_number("")
        e.voice_chip.click()
        assert Prov.started == 1 and e.voice_chip.text() == "Listening… click to stop"
        p.state_changed.emit(VoiceState.READY)
        w.navigate("recents")
        from PyQt6.QtTest import QTest
        from PyQt6.QtCore import Qt
        QTest.keyClick(w, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        assert w.stack.currentWidget() is w.pages["dialer"] and Prov.started == 2
    finally:
        registry.set_voice_provider(None)


def test_tray_dial_by_voice(shell, qapp):
    from PyQt6.QtCore import QObject, pyqtSignal
    from core.intelligence import VoiceState, registry
    from ui.shell.tray import ShellTray

    class Prov(QObject):
        state_changed = pyqtSignal(object)
        intent = pyqtSignal(object)
        started = 0
        def available(self): return True
        def start(self):
            Prov.started += 1
            self.state_changed.emit(VoiceState.LISTENING)
        def cancel(self): self.state_changed.emit(VoiceState.READY)

    w, st, store, rec = shell
    registry.set_voice_provider(None)
    t = ShellTray()
    t.bind_state(st)
    t.bind_shell(w)
    assert not t._act_voice.isVisible()                  # no voice dialing installed
    p = Prov()
    registry.set_voice_provider(p)
    try:
        assert t._act_voice.isVisible() and not t._act_voice.isEnabled()   # phone not connected
        connect(st)
        assert t._act_voice.isEnabled()
        w.hide()
        t._act_voice.trigger()                            # full window last used
        assert w.isVisible() and w.stack.currentWidget() is w.pages["dialer"] and Prov.started == 1
        p.state_changed.emit(VoiceState.READY)
        w.show_compact()
        w.compact.hide()
        t._act_voice.trigger()                            # compact last used
        assert w.compact.isVisible() and not w.isVisible() and Prov.started == 2
        p.state_changed.emit(VoiceState.READY)
        active_call(st)
        assert not t._act_voice.isEnabled()               # not during a call
        w.show_full()
    finally:
        registry.set_voice_provider(None)


def test_compact_window_stays_narrow(shell, qapp):
    from PyQt6.QtCore import QSettings
    from ui.shell.compact import MAX_HEIGHT, MAX_WIDTH, SIZE
    w, *_ = shell
    c = w.compact
    c.resize(900, 900)
    assert c.width() <= MAX_WIDTH and c.height() <= MAX_HEIGHT   # can't be stretched
    c.setMaximumSize(16777215, 16777215)           # pretend a big size was saved earlier
    c.resize(884, 755)
    QSettings("HandsFree", "HandsFree").setValue("compact/geometry", c.saveGeometry())
    c.setMaximumSize(MAX_WIDTH, MAX_HEIGHT)
    c._restore()
    assert (c.width(), c.height()) == SIZE


def test_compact_window_never_grows_while_typing(shell, qapp):
    w, st, *_ = shell
    connect(st)
    c = w.compact
    c.show()
    c.resize(340, 610)
    for t in ("3", "330555", "", "b", "bo", "bob", "", "2165", ""):
        c.entry.set_number(t)
        for _ in range(4):
            qapp.processEvents()
        assert c.height() == 610, t
    c.hide()


def _toast_text(win):
    from ui.shell.components.toast import _Toast
    t = win.findChild(_Toast, "Toast")
    return t.text() if t is not None and not t.isHidden() else ""


def test_mic_change_says_so(shell, qapp, monkeypatch):
    from ui.shell.components.controls import AudioSelector
    w, st, store, rec = shell
    devs = [ad.AudioDevice("", "System default"),
            ad.AudioDevice("alsa_input.usb-Apple_Inc._Studio_Display.mono-fallback",
                           "Studio Display Mono"),
            ad.AudioDevice("alsa_input.pci-0000_00_1f.3.HiFi__Mic2__source", "Built-in Microphone")]
    monkeypatch.setattr(AudioSelector, "_devices", lambda self, out: [] if out else devs)
    got = []
    w.audio_input_changed.connect(got.append)
    w.navigate("dialer")
    sel = w.pages["dialer"].findChild(AudioSelector)
    st.update("audio", input=devs[1].name)
    sel._choose(False, devs[1].name)                  # same mic: nothing to say
    assert _toast_text(w) == "" and got == []
    sel._choose(False, devs[2].name)
    assert got == [devs[2].name]
    assert _toast_text(w) == "Microphone: Built-in Microphone"
    w.hide()


def test_voice_miss_names_the_mic(shell, qapp):
    from core.intelligence import VoiceState, registry
    from PyQt6.QtCore import QObject, pyqtSignal

    class Prov(QObject):
        state_changed = pyqtSignal(object)
        intent = pyqtSignal(object)

        def available(self):
            return True

        def start(self):
            self.state_changed.emit(VoiceState.LISTENING)

        def cancel(self):
            self.state_changed.emit(VoiceState.READY)

    w, st, store, rec = shell
    w.show()
    w.navigate("dialer")
    e = w.pages["dialer"].entry
    p = Prov()
    registry.set_voice_provider(p)
    try:
        qapp.processEvents()
        p.state_changed.emit(VoiceState.LISTENING)
        assert _toast_text(w) == ""
        p.state_changed.emit(VoiceState.FAILED)
        assert _toast_text(w).startswith("Didn't catch that.\nListening with: ")
    finally:
        registry.set_voice_provider(None)
        w.hide()


_MULTI = ("BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Jordan Example\r\nTEL;TYPE=WORK:+14085550123\r\n"
          "TEL;TYPE=CELL:+13305550177\r\nTEL;TYPE=HOME:+13305550199\r\nEND:VCARD\r\n")


def test_contact_shows_every_number_and_prefers_mobile(shell, qapp):
    w, st, store, rec = shell
    connect(st)
    cid = store.upsert_contact(Contact(phone_uid="jx", display_name="Jordan Example",
                                       phone_number="+14085550123", raw_vcard=_MULTI))
    w.ctx.contacts._changed() if hasattr(w.ctx.contacts, "_changed") else None
    qapp.processEvents()
    page = w.pages["contacts"]
    row = next(r for r in _items(page) if r["id"] == cid)
    assert row["number"] == "+13305550177"
    assert row["subtitle"] == "(330) 555-0177 · Mobile · +2 more"
    d = page.detail
    d.show_contact(store.get_contact_by_id(cid))
    rows = [d._numbers.itemAt(i).widget() for i in range(d._numbers.count())]
    assert [r.number for r in rows] == ["+14085550123", "+13305550177", "+13305550199"]
    assert d._call.text().strip() == "Call mobile"
    d._call.click()
    assert rec["dial_requested"][-1] == ("+13305550177",)
    from ui.shell.widgets import IconButton
    rows[2].findChildren(IconButton)[0].click()          # the home number's own call button
    assert rec["dial_requested"][-1] == ("+13305550199",)


def test_settings_export_contacts(shell, qapp, tmp_path, monkeypatch):
    import csv
    from PyQt6.QtWidgets import QFileDialog
    w, *_ = shell
    out = tmp_path / "contacts"                          # no .csv: added for you
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
    w.navigate("settings")
    page = w.pages["settings"]
    page._export_btn.click()
    rows = list(csv.DictReader(open(f"{out}.csv", encoding="utf-8")))
    assert len(rows) == 3 and {r["First Name"] for r in rows} == {"Alice", "Bob", "Elena"}
    assert _toast_text(w) == "Exported 3 contacts to contacts.csv"


def test_make_number_default(shell, qapp):
    w, st, store, rec = shell
    cid = store.upsert_contact(Contact(phone_uid="jx", display_name="Jordan Example",
                                       phone_number="+14085550123", raw_vcard=_MULTI))
    w.ctx.contacts._changed()
    page = w.pages["contacts"]
    d = page.detail
    d.show_contact(store.get_contact_by_id(cid))
    rows = lambda: [d._numbers.itemAt(i).widget() for i in range(d._numbers.count())]
    work = rows()[0]
    assert not work.make_default.isHidden() and work.make_default.isEnabled()
    work.make_default.click()
    qapp.processEvents()
    assert store.get_contact_by_id(cid).default_number == "+14085550123"
    d.show_contact(store.get_contact_by_id(cid))
    assert d._call.text().strip() == "Call work"
    assert not rows()[0].make_default.isEnabled()        # now the default
    row = next(r for r in _items(page) if r["id"] == cid)
    assert row["number"] == "+14085550123" and "Work" in row["subtitle"]


# ── Messages (Google Messages for Web) ───────────────────────────────────────

class _FakeNote(QObject):
    closed = pyqtSignal()

    def __init__(self, title, message):
        super().__init__()
        self._t, self._m, self.shown, self.clicked = title, message, 0, 0

    def title(self):
        return self._t

    def message(self):
        return self._m

    def show(self):
        self.shown += 1

    def click(self):
        self.clicked += 1


def test_messages_page_starts_with_setup(shell):
    w, *_ = shell
    w.navigate("messages")
    page = w.pages["messages"]
    assert page.view is None and not page.intro.isHidden()       # nothing loads until set up
    assert not page.call_btn.isVisible()


def test_messages_unread_count_badges(shell, qapp):
    from ui.shell.pages.messages import unread_from_title
    w, st, *_ = shell
    assert unread_from_title("(3) Google Messages for web: Conversations") == 3
    assert unread_from_title("Google Messages for web") == 0
    w.pages["messages"]._on_title("(2) Google Messages for web")
    assert st.unread_messages == 2
    badge = w.sidebar.buttons["messages"]._badge
    assert not badge.isHidden() and badge.text() == "2"
    w.pages["messages"]._on_title("Google Messages for web")
    assert st.unread_messages == 0 and badge.isHidden()


def test_messages_notification_opens_conversation(shell, qapp):
    w, *_ = shell
    page = w.pages["messages"]
    w.navigate("recents")
    note = _FakeNote("Alice Anders", "See you at 5")
    page._present(note)
    summary, body, actions, kw = w.notifier.sent[-1]
    assert (summary, body, kw["category"]) == ("Alice Anders", "See you at 5", "im.received")
    nid = len(w.notifier.sent)
    note.closed.emit()                    # Google's page closes its own notification…
    opened = []
    page.open_conversation = opened.append
    w.notifier.action.emit(nid, "default")    # …the banner still opens the conversation
    assert note.clicked == 1 and w.stack.currentWidget() is page
    QTest.qWait(800)
    assert opened == ["Alice Anders"]


def test_messages_call_button_matches_contacts(shell):
    w, st, store, rec = shell
    page = w.pages["messages"]
    assert page.number_for("Alice Anders") == ("+13305550101", "Alice")
    assert page.number_for("Someone Unknown") == ("", "")
    assert page.number_for("(330) 555-0177") == ("(330) 555-0177", "(330) 555-0177")
    assert page.number_for("262966") == ("", "")                  # short codes: no Call
    page._set_peer("Bob Chen")
    assert not page.call_btn.isHidden() and page.call_btn.text() == "Call Bob"
    page.call_btn.click()
    assert rec["dial_requested"][-1][0] == "+12165550123"
    page._set_peer("")
    assert page.call_btn.isHidden()


def test_messages_knows_when_a_conversation_is_open():
    from ui.shell.pages.messages import in_conversation
    assert in_conversation("/web/conversations/CgidDx18-CCttx")
    assert not in_conversation("/web/conversations")
    assert not in_conversation("/web/conversations/new")


def test_messages_links_stay_inside_or_open_outside():
    from PyQt6.QtCore import QUrl
    from ui.shell.pages.messages import inside
    assert inside(QUrl("https://messages.google.com/web/conversations/12"))
    assert inside(QUrl("https://accounts.google.com/v3/signin/identifier"))
    assert not inside(QUrl("https://www.amazon.com/track"))
    assert not inside(QUrl("http://messages.google.com/"))


def test_messages_conversation_uses_the_name_font_bigger():
    from ui.shell.pages.messages import READING_CSS
    assert '"Google Sans"' in READING_CSS and "16px" in READING_CSS
    assert ".text-msg-content" in READING_CSS and "mws-message-compose .input" in READING_CSS
    assert ":not(mws-icon)" in READING_CSS               # icons keep their own font
    assert "mws-conversations-list .conversation-name" in READING_CSS


def test_messages_text_css_follows_font_and_size():
    from ui.shell.pages.messages import reading_css
    css = reading_css("Ubuntu", 18)
    assert '"Ubuntu", Roboto' in css
    assert "font-size: 18px" in css and "line-height: 24px" in css
    assert "font-size: 17px" in css                      # list previews one size smaller
    bad = reading_css('Evil"; } body { x', 16)              # a name can't break out of the rule
    assert '"Evil  body  x"' in bad and bad.count("{") == bad.count("}") == 3


def test_messages_text_prefs_are_clamped(monkeypatch):
    import ui.shell.pages.messages as m
    prefs = {"messages_font": "Ubuntu", "messages_font_size": 99}
    monkeypatch.setattr(m, "load_pref", lambda k, d=None: prefs.get(k, d))
    assert m.text_prefs() == ("Ubuntu", 20)
    prefs.clear()
    assert m.text_prefs() == ("Google Sans", 16)


def test_settings_messages_text_card(qapp, monkeypatch):
    import ui.shell.pages.messages as m
    import ui.shell.pages.messages_text_card as card
    from core.state import AppState
    saved = {}
    monkeypatch.setattr(m, "load_pref", lambda k, d=None: d)
    monkeypatch.setattr(card, "save_pref", lambda k, v: saved.__setitem__(k, v))

    class Ctx:
        state = AppState()
    c = card.MessagesTextCard(Ctx())
    assert c.choice() == ("Google Sans", 16) and not c.reset_btn.isEnabled()
    assert c.font_box.itemData(1) == "Roboto"
    assert c.note.isVisibleTo(c) == ("Google Sans" not in card.QFontDatabase.families())

    c.size_slider.setValue(18)
    assert Ctx.state.messages_text == ("Google Sans", 18) and c.size_lbl.text() == "18 px"
    assert "font-size: 18px" in c.s_in.styleSheet() and "font-size: 17px" in c.s_snip.styleSheet()
    c.font_box.setCurrentIndex(1)
    assert Ctx.state.messages_text == ("Roboto", 18) and c.reset_btn.isEnabled()
    c._save.timeout.emit()
    assert saved == {"messages_font": "Roboto", "messages_font_size": 18}
    c.reset()
    assert Ctx.state.messages_text == ("Google Sans", 16)


def test_settings_has_messages_text(shell):
    w, *_ = shell
    assert w.pages["settings"].messages_text.font_box.count() > 2


def test_messages_blocks_googles_emoji_font():
    from ui.shell.pages.messages import blocks
    assert blocks("https://fonts.gstatic.com/s/notocoloremoji/v32/Yq6P-KqIXTD0t4D9z1ESnKM3-HpFabsE4tq3luCC7p-aXxcn.0.woff2")
    assert blocks("https://fonts.googleapis.com/css2?family=Noto+Color+Emoji&display=swap")
    assert not blocks("https://fonts.gstatic.com/s/googlesans/v58/4UaGrENHsxJlGDuGo1OIlL3Owp4.woff2")
    assert not blocks("https://messages.google.com/web/conversations")


def test_tray_open_messages_only_when_set_up(shell, qapp):
    from ui.shell.tray import ShellTray
    w, st, *_ = shell
    t = ShellTray()
    t.bind_state(st)
    t.bind_shell(w)
    assert not st.messages_on and not t._act_messages.isVisible()   # not set up: hidden
    st.set("messages_on", True)
    assert t._act_messages.isVisible() and t._act_messages.text() == "Open Messages"
    st.set("unread_messages", 2)
    assert t._act_messages.text() == "Open Messages (2 unread)"
    w.navigate("recents")
    t._act_messages.trigger()
    assert w.stack.currentWidget() is w.pages["messages"]
    st.set("messages_on", False)                                    # turned off
    assert not t._act_messages.isVisible()


def test_bring_forward_reopens_a_window_behind_others(shell, qapp, monkeypatch):
    w, *_ = shell
    events = []
    monkeypatch.setattr(w, "hide", lambda: events.append("hide"))
    monkeypatch.setattr(w, "isActiveWindow", lambda: False)        # open, but behind
    w._shown_at = -1e9                                             # …for a while
    w.bring_forward(w)
    QTest.qWait(150)
    assert events == ["hide"] and w.isVisible()
    events.clear()
    monkeypatch.setattr(w, "isActiveWindow", lambda: True)         # already in front
    w.bring_forward(w)
    assert events == []


def test_tray_open_handsfree_goes_to_the_start_page(shell, qapp):
    from ui.shell.tray import ShellTray
    w, st, *_ = shell
    t = ShellTray()
    t.bind_state(st)
    t.bind_shell(w)
    w.cfg.ui.start_page = "contacts"
    w.navigate("messages")
    t._act_show.trigger()
    assert w.stack.currentWidget() is w.pages["contacts"]
    w.cfg.ui.start_page = "last"                         # "Last page used": stays put
    w.navigate("messages")
    t._act_show.trigger()
    assert w.stack.currentWidget() is w.pages["messages"]


def test_compact_switch_both_ways(shell, qapp):
    w, *_ = shell
    w.navigate("dialer")
    sw = w.pages["dialer"].compact_switch
    assert not sw.switch.isChecked()
    sw.switch.click()                                     # full → compact
    qapp.processEvents()
    assert w.mode == "compact" and w.compact.isVisible()
    assert not sw.switch.isChecked()                      # reset for next time
    back = w.compact.expand
    assert back.switch.isChecked()
    back.switch.click()                                   # compact → full, on the Dialer
    QTest.qWait(150)
    assert w.mode == "full" and not w.compact.isVisible()
    assert w.stack.currentWidget() is w.pages["dialer"]
    assert back.switch.isChecked()


def test_messages_notifications_cleared_when_all_read(shell):
    """The dock counts notifications left in GNOME's list; once Google's
    page shows nothing unread, ours are taken out."""
    w, st, *_ = shell
    page = w.pages["messages"]
    w.navigate("recents")
    page._present(_FakeNote("Alice Anders", "See you at 5"))
    page._present(_FakeNote("Bob Chen", "On my way"))
    ids = list(page._notes)
    assert len(ids) == 2
    page._on_title("(2) Google Messages")
    assert w.notifier.closed_ids == []                 # still unread: kept
    page._on_title("Google Messages")
    assert sorted(w.notifier.closed_ids) == sorted(ids) and page._notes == {}
    assert st.unread_messages == 0


def test_bring_forward_leaves_a_window_that_just_opened(shell, qapp, monkeypatch):
    """Launching opens the window, then asks for it again while GNOME is still
    focusing it: that must not hide and reopen it (a visible flicker)."""
    w, *_ = shell
    w.show_and_raise()                                             # just opened
    events = []
    monkeypatch.setattr(w, "hide", lambda: events.append("hide"))
    monkeypatch.setattr(w, "isActiveWindow", lambda: False)        # not focused yet
    w.show_and_raise()
    QTest.qWait(150)
    assert events == [] and w.isVisible()


def _setup_problem():
    from core.services import setup_check as sc
    return sc.SetupReport(sc.evaluate(sc.Facts(
        adapters=[{"powered": True}], phones=[{"name": "Pixel", "path": "/p"}],
        registration=sc.REG_CONFLICT)), checked=True)


def test_setup_problem_opens_set_up_page_once(shell, qapp):
    w, st, _, _ = shell
    w.navigate("contacts")
    st.set("setup", _setup_problem())
    assert w.stack.currentWidget() is w.pages["setup"]
    w.navigate("contacts")
    from core.services import setup_check as sc
    st.set("setup", sc.SetupReport(st.setup.checks, True, message="again"))
    assert w.stack.currentWidget() is w.pages["contacts"]     # only the first time


def test_setup_problem_while_hidden_notifies_and_opens(shell, qapp):
    w, st, _, _ = shell
    w.hide()
    st.set("setup", _setup_problem())
    summary, body, actions, _ = w.notifier.sent[-1]
    assert summary == "OmniHook needs setting up" and "phone-call role" in body
    w._on_notification_action(w._setup_nid, "default")
    assert w.stack.currentWidget() is w.pages["setup"]


def test_setup_action_command_and_fix_button_on_phone_card(shell, qapp):
    w, st, _, _ = shell
    got = []
    w.setup_action_requested.connect(got.append)
    w.command("setup_action", "fix_calls")
    assert got == ["fix_calls"]
    st.set("setup", _setup_problem())
    w.navigate("contacts")
    w._connect_preferred()
    assert w.stack.currentWidget() is w.pages["setup"]


def test_first_run_shows_recommendations_once(shell, qapp):
    from PyQt6.QtCore import QSettings
    from core.services import setup_check as sc
    w, st, _, _ = shell
    QSettings("OmniHook", "OmniHook").remove("shell/setup_seen")
    w.navigate("contacts")
    ready_with_tip = sc.SetupReport(sc.evaluate(sc.Facts(
        adapters=[{"powered": True}], phones=[{"name": "Pixel", "path": "/p"}],
        registration=sc.REG_OK, voice="missing")), checked=True)
    st.set("setup", ready_with_tip)
    assert w.stack.currentWidget() is w.pages["setup"]
    assert QSettings("OmniHook", "OmniHook").value("shell/setup_seen", type=bool)
    w._setup_announced = False                       # as on the next start
    w.navigate("contacts")
    st.set("setup", sc.SetupReport(ready_with_tip.checks, True, message="x"))
    assert w.stack.currentWidget() is w.pages["contacts"]


def test_empty_suggestions_heading_stays_at_top(qapp):
    from types import SimpleNamespace
    from ui.shell.components.controls import ContactSuggestions
    ctx = SimpleNamespace(suggestions=SimpleNamespace(set_region=lambda r: None,
                                                      suggest=lambda q, n: []),
                          state=SimpleNamespace(region="US"), fmt=str)
    w = ContactSuggestions(ctx)
    w.resize(600, 900)
    w.show()
    w.update_for("")
    qapp.processEvents()
    assert w.title.text() == "Favorites and frequent"
    assert w.title.geometry().top() < 40                     # not halfway down
    mid = w.empty.geometry().center().y()
    assert 350 < mid < 550                                     # message centred
    w.close()


def test_dialer_placeholder_fits(shell, qapp):
    w, *_ = shell
    from PyQt6.QtWidgets import QLineEdit
    fields = [f for f in w.pages["dialer"].findChildren(QLineEdit) if f.placeholderText()]
    assert fields and all(f.placeholderText() == "Name or number" for f in fields)


def test_sidebar_follows_text_size_and_can_be_dragged(shell, qapp):
    from ui.design import typescale as t
    from ui.shell.sidebar import FULL_W
    w, *_ = shell
    sb, edge = w.sidebar, w.sidebar_edge
    saved = []
    w.ui_option_changed.connect(lambda k, v: saved.append((k, v)))
    w.resize(1100, 760); w.show(); qapp.processEvents()
    assert sb.width() == FULL_W
    t.set_text("", 1.2)
    try:
        sb.retheme()
        assert sb.width() == round(FULL_W * 1.2)              # grows with GNOME's text
        sb.set_dragged_width(320); edge.resized.emit(sb.dragged_w)
        assert sb.width() == 320 and ("sidebar_width", 320) in saved
        sb.set_dragged_width(9999)
        assert sb.width() == sb.MAX_W                         # kept sensible
        edge.mouseDoubleClickEvent(None)                      # reset
        assert sb.width() == round(FULL_W * 1.2) and ("sidebar_width", 0) in saved
    finally:
        t.set_text("", 1.0)
        sb.retheme()


def test_compact_new_message_chip_opens_messages(shell, qapp):
    w, state, *_ = shell
    c = w.compact
    vis = lambda: c.new_msg.isVisibleTo(c)
    assert not vis()
    state.set("unread_messages", 1)
    assert vis() and c.new_msg.text().startswith("New message")
    state.set("unread_messages", 3)
    assert "3 new messages" in c.new_msg.text()
    w.mode = "compact"; c.show(); qapp.processEvents()
    c.new_msg.click(); qapp.processEvents()
    assert w.mode == "full" and not c.isVisible()
    assert w.stack.currentWidget() is w.pages["messages"]
    state.set("unread_messages", 0)
    assert not vis()


def test_compact_new_message_chip_during_a_call(shell, qapp):
    w, st, store, rec = shell
    connect(st)
    active_call(st)
    before = st.call
    w.command("compact"); qapp.processEvents()
    st.set("unread_messages", 1)
    assert w.compact.new_msg.isVisibleTo(w.compact)
    w.compact.new_msg.click(); qapp.processEvents()
    assert w.isVisible() and not w.compact.isVisible()
    assert w.stack.currentWidget() is w.pages["messages"]
    assert w.sidebar.callbar.isVisibleTo(w)           # one click back to the call
    assert st.call == before and rec["hangup_requested"] == []


def test_call_level_meters_follow_the_audio(shell, qapp):
    w, st, *_ = shell
    levels = [(0.8, 0.4)]
    w.ctx.call_levels = lambda: levels[0]
    connect(st)
    active_call(st)
    qapp.processEvents()
    sel = w.call_view.audio_row
    spk, mic = sel.speaker._level, sel.mic._level
    assert spk.isVisible() and mic.isVisible() and sel._meter_timer.isActive()
    sel._tick_meters()
    assert spk.level == pytest.approx(0.8) and mic.level == pytest.approx(0.4)
    levels[0] = (0.0, 0.0)
    sel._tick_meters()
    assert 0.0 < spk.level < 0.8                      # settles back, not instantly
    assert spk.width() > 0 and spk.y() > sel.speaker.height() // 2   # along the bottom
    st.set("call", CallInfo())
    qapp.processEvents()
    assert not spk.isVisible() and not sel._meter_timer.isActive()


def test_levels_scale_and_share_one_reading(monkeypatch):
    import audio.manager as am

    class B:
        on_link_lost = None
        reads = 0

        def take_levels(self):
            B.reads += 1
            return 32767, 0
    monkeypatch.setattr(am, "SCOBridge", B)
    m = am.AudioManager()
    first = m.take_levels()
    assert first[0] == pytest.approx(1.0, abs=0.01) and first[1] == 0.0
    assert m.take_levels() == first and B.reads == 1        # same tick → same reading


def test_bridge_measures_peaks_without_changing_audio():
    import struct
    from audio.sco_bridge import SCOBridge
    b = SCOBridge()
    pcm = struct.pack("<8h", 0, 100, -2000, 5, 0, 0, 0, 0)
    before = bytes(pcm)
    b._measure("tx", pcm)
    assert pcm == before and b._peak["tx"] == 2000
    b._running = True
    assert b.take_levels() == (0, 2000) and b.take_levels() == (0, 0)


def test_mic_meter_ignores_faint_echo(monkeypatch):
    import audio.manager as am
    faint = int(32768 * 10 ** (-48 / 20))          # −48 dB: leftover echo

    class B:
        on_link_lost = None

        def take_levels(self):
            return faint, faint
    monkeypatch.setattr(am, "SCOBridge", B)
    spk, mic = am.AudioManager().take_levels()
    assert spk > 0.1 and mic == 0.0


def test_voice_dial_uses_dictation_chimes(shell, qapp, _silent_chimes):
    """Rising chime once it can hear you, falling when listening ends;
    nothing for the other steps."""
    from PyQt6.QtCore import QObject, pyqtSignal
    from core.intelligence import VoiceState, registry

    class Fake(QObject):
        state_changed = pyqtSignal(object)
        intent = pyqtSignal(object)
        def available(self): return True
        def start(self): self.state_changed.emit(VoiceState.STARTING)
        def cancel(self): self.state_changed.emit(VoiceState.READY)

    w, st, *_ = shell
    connect(st)
    fake = Fake()
    registry.set_voice_provider(fake)
    try:
        played = _silent_chimes
        played.clear()
        w.pages["dialer"].entry.voice.click()
        assert played == []                              # still getting ready
        fake.state_changed.emit(VoiceState.LISTENING)
        assert "start" in played and "stop" not in played
        fake.state_changed.emit(VoiceState.PROCESSING)
        assert played[-1] == "stop"
        n = len(played)
        fake.state_changed.emit(VoiceState.CONFIRM)
        assert len(played) == n
    finally:
        registry.clear()


def test_chime_twice_at_once_plays_once(monkeypatch):
    import audio.chime as chime_mod
    import importlib
    real = importlib.reload(chime_mod)                   # the real play, not the test stub
    calls = []
    monkeypatch.setattr(real.shutil, "which", lambda _: "/usr/bin/paplay")
    monkeypatch.setattr(real.subprocess, "Popen", lambda *a, **k: calls.append(a))
    monkeypatch.setattr(real, "path", lambda name: name)
    real._last.clear()
    real.play("start"); real.play("start"); real.play("stop")
    assert len(calls) == 2


def test_count_badge_is_a_pill_with_a_white_number(qapp):
    from PyQt6.QtGui import QColor
    from ui.shell.sidebar import NavButton
    b = NavButton("messages", "Messages", "message", "Ctrl+5")
    b.resize(200, 38)
    b.set_badge(12)
    badge = b._badge
    assert badge.isVisibleTo(b) and badge.height() == 18 and badge.width() > 18
    img = badge.grab().toImage()
    assert img.pixelColor(0, 0).alpha() < 60             # corners are rounded off
    # the number is drawn in white: some near-white pixels in the middle row
    mid = img.height() // 2
    assert any(img.pixelColor(x, mid).lightness() > 220 for x in range(img.width()))
    b.set_badge(0)
    assert not badge.isVisibleTo(b)


def test_messages_unread_counts_unread_chats(shell, qapp):
    """Google drops the title's "(1)" while its page is on screen; the chat
    stays unread (bold) in its list, so the count stays until it's opened."""
    from ui.shell.pages.messages import unread_count
    assert unread_count(2, 0) == 2                 # title cleared, list still unread
    assert unread_count(0, 3) == 3                 # list not caught up yet
    assert unread_count(-1, 1) == 1                # no list: the title alone
    assert unread_count(None, 0) == 0              # script failed
    w, st, *_ = shell
    m = w.pages["messages"]
    m._on_title("(1) Google Messages for web")
    m._on_title("Google Messages for web")         # Google marks it seen
    m._set_unread(1)                               # …but the list still has it unread
    assert st.unread_messages == 1
    m._set_unread(0)                               # opened
    assert st.unread_messages == 0


def test_settings_shows_an_available_update(shell, qapp):
    from core.services import update_check as uc
    w, *_ = shell
    s = w.pages["settings"]
    w.updates._fetch = lambda: uc.Release("99.0.0", "https://example.invalid/r", "")
    s._upd_check.click()
    assert not s._upd_get.isHidden() and "99.0.0" in s._upd_get.text()
    assert "99.0.0" in s._upd_note.text()
    w.updates._fetch = lambda: uc.Release("0.0.1", "u", "")
    s._upd_check.click()
    assert s._upd_get.isHidden() and "latest" in s._upd_note.text()
    from ui.shell.widgets import palette
    assert palette().success in s._upd_note.styleSheet()    # green when up to date


def test_settings_apt_update_opens_software_updater(shell, qapp, monkeypatch):
    from core.services import update_check as uc
    w, *_ = shell
    s = w.pages["settings"]
    opened = []
    monkeypatch.setattr(uc, "open_software_updater", lambda: opened.append(1) or True)
    w.updates._fetch = lambda: uc.Release("99.0.0", "https://example.invalid/r", "", apt=True)
    s._upd_check.click()
    assert s._upd_get.text() == "Open Software Updater" and "Software Updater" in s._upd_note.text()
    s._upd_get.click()
    assert opened == [1]

    assert any("99.0.0" in n[0] for n in w.notifier.sent)    # announced once


def test_call_audio_quality_is_spelled_out():
    from ui.shell.call_view import codec_label
    assert codec_label({"running": True, "sample_rate": 16000, "codec": "mSBC"}, 2) == "HD voice · mSBC 16 kHz"
    assert codec_label({"running": True, "sample_rate": 8000, "codec": "CVSD"}, 1) == "Standard voice · CVSD 8 kHz"
    assert codec_label({}, 1) == "Standard voice · CVSD"


def test_report_a_problem_saves_a_clean_report(shell, qapp, tmp_path, monkeypatch):
    from PyQt6.QtGui import QDesktopServices
    from core.services import report
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda u: opened.append(u.toString()))
    monkeypatch.setattr(report, "save", lambda text, folder=None: _save(tmp_path, text))
    w, *_ = shell
    d = w.pages["diagnostics"]
    import logging
    monkeypatch.setattr(logging.getLogger(), "level", logging.INFO)
    logging.getLogger("test").info("Calling Alice Anders at +13305550101 via AA:BB:CC:11:22:33")
    d.report_problem()
    text = (tmp_path / "r.txt").read_text()
    assert "Alice" not in text and "5550101" not in text and "AA:BB:CC" not in text
    assert "<contact>" in text and "<number>" in text
    assert "diagnostics — 20" in text                         # the date stays
    assert opened == [report.ISSUES]


def _save(folder, text):
    p = folder / "r.txt"
    p.write_text(text)
    return p


def test_getting_started_steps():
    from ui.shell.pages.getting_started import steps
    s = {x.key: x for x in steps(False, 0, 0, False, False, True)}
    assert s["connect"].action == "Connect" and s["contacts"].action == ""   # sync needs a phone
    assert s["call"].action == "Open Dialer" and s["dictation"].optional
    s = {x.key: x for x in steps(True, 120, 3, True, True, True)}
    assert all(x.done and not x.action for x in s.values())
    assert "120" in s["contacts"].title
    assert "dictation" not in {x.key for x in steps(True, 1, 1, True, False, False)}


def test_getting_started_on_setup_page(shell, qapp):
    w, st, *_ = shell
    g = w.pages["setup"].getting_started
    assert "call" not in g.buttons or g.buttons["call"].text() == "Open Dialer"
    g._go("call")
    assert w._page == "dialer"


def test_voice_dial_level_line_while_listening(shell, qapp, monkeypatch):
    from PyQt6.QtCore import QObject, pyqtSignal
    from core.intelligence import VoiceState, registry
    from intelligence import mic

    class Fake(QObject):
        state_changed = pyqtSignal(object)
        intent = pyqtSignal(object)
        def available(self): return True
        def start(self): self.state_changed.emit(VoiceState.LISTENING)
        def cancel(self): self.state_changed.emit(VoiceState.READY)

    w, st, *_ = shell
    connect(st)
    fake = Fake()
    registry.set_voice_provider(fake)
    try:
        e = w.pages["dialer"].entry
        monkeypatch.setattr(mic, "current_level", lambda: 0.7)
        e.voice.click()
        assert not e.voice_meter.isHidden() and e._voice_meter_timer.isActive()
        e._tick_voice_meter()
        assert e.voice_meter.level == 0.7
        assert e.voice_meter.width() > 0 and e.voice_meter.parentWidget() is e._meter_row
        fake.state_changed.emit(VoiceState.PROCESSING)
        assert e.voice_meter.isHidden() and not e._voice_meter_timer.isActive()
    finally:
        registry.clear()


def test_attachment_names_never_overwrite(tmp_path):
    from ui.shell.pages.messages import unique_name
    assert unique_name(tmp_path, "clip.mp4") == "clip.mp4"
    (tmp_path / "clip.mp4").write_bytes(b"x")
    (tmp_path / "clip (1).mp4").write_bytes(b"x")
    assert unique_name(tmp_path, "clip.mp4") == "clip (2).mp4"
    assert unique_name(tmp_path, "../../etc/passwd") == "passwd"     # no folders from the page
    assert unique_name(tmp_path, "") == "attachment"


def _settings_with_previous(shell, monkeypatch, prev="2.0.9"):
    from PyQt6.QtWidgets import QMessageBox
    w, st, *_ = shell
    s = w.pages["settings"]
    s._prev_version = prev
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    restarted = []
    monkeypatch.setattr(s, "restart_omnihook", lambda: restarted.append(1))
    s._show_back()
    return w, st, s, restarted


def _run_rollback(s, qapp):
    import time
    s._upd_back.click()
    end = time.monotonic() + 5
    while s._rollback is not None and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.02)


def test_go_back_button_installs_previous_and_restarts(shell, qapp, monkeypatch):
    from core.services import update_check as uc
    asked = []
    monkeypatch.setattr(uc, "rollback_command", lambda to, skip="": asked.append(to) or ["true"])
    w, st, s, restarted = _settings_with_previous(shell, monkeypatch)
    assert not s._upd_back.isHidden() and s._upd_back.text() == "Go back to 2.0.9"
    _run_rollback(s, qapp)
    assert asked == ["2.0.9"] and restarted == [1]


def test_go_back_cancelled_or_failed_changes_nothing(shell, qapp, monkeypatch):
    from core.services import update_check as uc
    w, st, s, restarted = _settings_with_previous(shell, monkeypatch)
    monkeypatch.setattr(uc, "rollback_command", lambda to, skip="": ["sh", "-c", "exit 126"])
    _run_rollback(s, qapp)
    assert restarted == [] and "Cancelled" in s._upd_note.text() and s._upd_back.isEnabled()
    monkeypatch.setattr(uc, "rollback_command", lambda to, skip="": ["false"])
    _run_rollback(s, qapp)
    assert restarted == [] and "Couldn't go back" in s._upd_note.text()


def test_go_back_not_during_a_call(shell, qapp, monkeypatch):
    from core.services import update_check as uc
    ran = []
    monkeypatch.setattr(uc, "rollback_command", lambda to, skip="": ran.append(1) or ["true"])
    w, st, s, restarted = _settings_with_previous(shell, monkeypatch)
    monkeypatch.setattr(s, "_in_call", lambda: True)
    s._show_back()
    assert not s._upd_back.isEnabled()
    s._go_back()
    assert ran == []


def test_no_go_back_without_an_earlier_version(shell, qapp, monkeypatch):
    w, st, s, _ = _settings_with_previous(shell, monkeypatch, prev="")
    assert s._upd_back.isHidden()


def test_after_going_back_asks_for_a_report(shell, qapp, monkeypatch):
    from core.services import update_check as uc
    w, *_ = shell
    sent, reported = [], []
    monkeypatch.setattr(uc, "went_back_from", lambda: "9.9.9")
    monkeypatch.setattr(uc, "asked_about", lambda v: sent.append(("asked", v)))
    monkeypatch.setattr(w.notifier, "available", True, raising=False)
    monkeypatch.setattr(w.notifier, "notify", lambda title, body, actions=None: sent.append(title) or 77)
    w.ask_after_going_back()
    assert ("asked", "9.9.9") in sent and "You went back from OmniHook 9.9.9" in sent
    monkeypatch.setattr(w.pages["diagnostics"], "report_problem", lambda title="": reported.append(title))
    w._on_notification_action(77, "default")
    assert reported == ["Went back from 9.9.9"]


def test_fix_release_named_in_settings(shell, qapp):
    from core.services import update_check as uc
    w, *_ = shell
    s = w.pages["settings"]
    w.updates._fetch = lambda: uc.Release("99.0.0.1", "u", "", apt=True)
    s._upd_check.click()
    assert "A fix for 99.0.0." in s._upd_note.text()


def test_issue_title_carries_only_the_version():
    from core.services import report
    assert report.issue_url() == report.ISSUES
    assert report.issue_url("Went back from 2.0.12") == report.ISSUES + "?title=Went%20back%20from%202.0.12"


def test_installed_underneath_asks_once_to_restart(shell, qapp, monkeypatch):
    from core.services import update_check as uc
    w, *_ = shell
    sent, restarts = [], []
    monkeypatch.setattr(uc, "installed_version", lambda: "99.0.0")
    monkeypatch.setattr(w.notifier, "available", True, raising=False)
    monkeypatch.setattr(w.notifier, "notify", lambda title, body, actions=None: sent.append(title) or 55)
    monkeypatch.setattr(w, "restart_app", lambda: restarts.append(1) or True)
    monkeypatch.setattr(w, "in_call", lambda: True)
    w.check_installed()
    assert sent == []                                      # never during a call
    monkeypatch.setattr(w, "in_call", lambda: False)
    w.check_installed()
    w.check_installed()
    assert sent == ["OmniHook 99.0.0 is installed"]        # once
    w._on_notification_action(55, "default")
    assert restarts == [1]
    s = w.pages["settings"]
    s._show_updates()
    assert s._upd_get.text() == "Restart OmniHook" and "99.0.0 is installed" in s._upd_note.text()
    assert s._upd_back.isHidden()                          # restart first
    s._upd_get.click()
    assert restarts == [1, 1]


def test_restart_never_during_a_call(shell, qapp, monkeypatch):
    from PyQt6.QtCore import QProcess
    w, *_ = shell
    started, quits = [], []
    monkeypatch.setattr(QProcess, "startDetached", lambda *a: started.append(a) or True)
    w.quit_requested.connect(lambda: quits.append(1))
    monkeypatch.setattr(w, "in_call", lambda: True)
    assert w.restart_app() is False and started == [] and quits == []
    monkeypatch.setattr(w, "in_call", lambda: False)
    assert w.restart_app() is True and len(started) == 1 and quits == [1]


def test_voicemail_number_cleaned():
    from core.services import voicemail
    assert voicemail.clean("(216) 555-0123") == "2165550123"
    assert voicemail.clean("*86") == "*86" and voicemail.clean("+1 216-555-0123") == "+12165550123"
    assert voicemail.clean("call me; rm") == ""


def test_call_voicemail_only_when_connected(shell, qapp, monkeypatch):
    from core.services import voicemail
    w, st, _, rec = shell
    d = w.pages["dialer"]
    w.navigate("dialer")
    qapp.processEvents()
    assert d.vm_call.isHidden()                            # not connected: hidden
    connect(st)
    qapp.processEvents()
    assert not d.vm_call.isHidden()
    monkeypatch.setattr(voicemail, "number", lambda: "")
    d.vm_call.click()
    assert rec["dial_requested"] == [] and w._page == "settings"   # set it first
    monkeypatch.setattr(voicemail, "number", lambda: "2165550123")
    d.vm_call.click()
    assert rec["dial_requested"] == [("2165550123",)]


def test_voicemail_on_phone_only_when_reachable(shell, qapp, monkeypatch):
    w, st, *_ = shell
    d = w.pages["dialer"]
    screen = w.pages["phone_screen"].screen
    opened = []
    monkeypatch.setattr(type(screen), "reachable", property(lambda s: s._test_reachable))
    screen._test_reachable = False
    monkeypatch.setattr(screen, "show_phone_app", lambda: opened.append(1) or True)
    d.update_voicemail()
    assert d.vm_open.isHidden()
    screen._test_reachable = True
    screen.changed.emit()
    assert not d.vm_open.isHidden()
    d.vm_open.click()
    assert opened == [1]


def test_settings_saves_voicemail_number(shell, qapp):
    from core.services import voicemail
    w, *_ = shell
    s = w.pages["settings"]
    s._vm.setText("(216) 555-0123")
    s._vm.editingFinished.emit()
    assert s._vm.text() == "2165550123" and voicemail.number() == "2165550123"


def test_phone_app_opened_on_call_history(monkeypatch):
    from PyQt6.QtCore import QProcess
    from core.services import phone_screen as ps
    started = []
    monkeypatch.setattr(QProcess, "startDetached", lambda prog, args: started.append([prog, *args]) or True)
    screen = ps.PhoneScreen(checker=lambda **k: ps.Status(state=ps.READY, serial="S1"))
    monkeypatch.setattr(screen, "open", lambda: None)
    screen.status = ps.Status(state=ps.READY, serial="S1")
    assert screen.show_phone_app()
    assert started == [["adb", "-s", "S1", "shell", ps.PhoneScreen.OPEN_PHONE_APP]]
    assert "telecom get-default-dialer" in ps.PhoneScreen.OPEN_PHONE_APP   # the default Phone app
    screen.status = ps.Status(state=ps.NO_TOOLS)
    assert not screen.show_phone_app()


def test_charging_read_from_dumpsys():
    from core.services import phone_screen as ps
    base = "Current Battery Service state:\n  AC powered: {}\n  USB powered: {}\n  Wireless powered: false\n  status: 2\n  level: 55\n"
    assert ps.parse_charging(base.format("true", "false")) is True
    assert ps.parse_charging(base.format("false", "true")) is True
    assert ps.parse_charging(base.format("false", "false")) is False
    assert ps.parse_charging("error: device offline") is None


def test_battery_bolt_only_while_charging(qapp):
    from ui.shell.widgets import BatteryGlyph
    g = BatteryGlyph()
    g.set_level(3, True)
    assert g.width() == 24 + g.BOLT_W and "charging" in g.toolTip()
    g.set_level(3, None)
    assert g.width() == 24 and "charging" not in g.toolTip()
    g.set_level(None, True)
    assert g.isHidden()


def test_charging_shown_from_adb_and_cleared_when_unreachable(shell, qapp, monkeypatch):
    w, st, *_ = shell
    connect(st)
    screen = w.pages["phone_screen"].screen
    screen.charging.connect(w._on_charging)
    monkeypatch.setattr(type(screen), "reachable", property(lambda s: s._test_reachable))
    screen._test_reachable = True
    monkeypatch.setattr(screen, "read_charging", lambda: screen.charging.emit(True))
    st.update("phone", battery=3)
    w.check_charging()
    assert st.phone.charging is True
    from ui.shell.widgets import BatteryGlyph
    assert "charging" in w.sidebar.findChildren(BatteryGlyph)[0].toolTip()
    screen._test_reachable = False
    w.check_charging()
    assert st.phone.charging is None                      # unknown again, no bolt


def test_charging_check_asks_adb_when_phone_screen_isnt_open(shell, qapp, monkeypatch):
    """The phone plugged in while another page is showing is still noticed."""
    w, st, *_ = shell
    connect(st)
    screen = w.pages["phone_screen"].screen
    asked = []
    monkeypatch.setattr(type(screen), "reachable", property(lambda s: False))
    monkeypatch.setattr(screen, "refresh", lambda *a, **k: asked.append(1))
    w.check_charging()                                     # the minute timer
    assert asked == [1]
    w.check_charging(probe=False)                          # Phone screen's own answer: no loop
    assert asked == [1]


def test_battery_listener_follows_the_reachable_phone(qapp, monkeypatch):
    from PyQt6.QtCore import QProcess
    from core.services import phone_screen as ps
    started, reads, seen = [], [], []
    monkeypatch.setattr(QProcess, "start", lambda self, prog, args: started.append([prog, *args]))
    s = ps.PhoneScreen(checker=lambda **k: ps.Status())
    monkeypatch.setattr(s, "read_charging", lambda: reads.append(1))
    monkeypatch.setattr(s, "_start_devices_watch", lambda: None)
    s.charging.connect(seen.append)
    s.status = ps.Status(state=ps.READY, serial="S1")
    s.watch_charging()
    assert started[-1][:3] == ["adb", "-s", "S1"] and "battery_status:I" in started[-1]
    assert reads == [1]                                   # the state right now
    s.changed.emit()                                      # same phone: no new listener
    assert len(started) == 1
    s.status = ps.Status(state=ps.NO_TOOLS)               # gone: stop, and unknown
    s.changed.emit()
    assert seen[-1] is None
    s.stop_watching()


def test_battery_events_are_the_only_log_read():
    from core.services import phone_screen as ps
    ev = ps.PhoneScreen.BATTERY_EVENTS
    assert ev[:3] == ["logcat", "-b", "events"] and ev[-2:] == ["battery_status:I", "*:S"]


def test_phone_screen_checks_again_after_a_change_mid_check(qapp, monkeypatch):
    """adb reports a phone twice as it connects; the second must not be lost."""
    import threading
    from core.services import phone_screen as ps
    runs = []
    s = ps.PhoneScreen(checker=lambda **k: ps.Status(state=ps.READY, serial="S1"))
    monkeypatch.setattr(threading, "Thread",
                        lambda target, **k: type("T", (), {"start": lambda self: runs.append(target)})())
    s.refresh()
    s.refresh()                                            # mid-check: remembered
    assert len(runs) == 1
    runs.pop()()                                           # the first check finishes
    qapp.processEvents()
    assert len(runs) == 1                                  # …and the second one runs
    runs.pop()()
    qapp.processEvents()
    assert runs == [] and s.status.state == ps.READY


def test_unplugging_clears_charging_even_if_listener_ended_first(qapp, monkeypatch):
    """The battery listener ends as the cable comes out, before the check says
    the phone is gone: the bolt must still clear."""
    from PyQt6.QtCore import QProcess
    from core.services import phone_screen as ps
    procs, seen = [], []
    monkeypatch.setattr(QProcess, "start", lambda self, prog, args: procs.append(self))
    s = ps.PhoneScreen(checker=lambda **k: ps.Status())
    monkeypatch.setattr(s, "read_charging", lambda: s.charging.emit(True))
    monkeypatch.setattr(s, "_start_devices_watch", lambda: None)
    monkeypatch.setattr(s, "refresh", lambda *a, **k: None)
    s.charging.connect(seen.append)
    s.status = ps.Status(state=ps.READY, serial="S1")
    s.watch_charging()
    assert seen == [True]
    procs[-1].finished.emit(0, QProcess.ExitStatus.NormalExit)   # cable out: listener ends
    s.status = ps.Status(state=ps.NO_TOOLS)                      # then the check: no phone
    s.changed.emit()
    assert seen[-1] is None
    s.stop_watching()
