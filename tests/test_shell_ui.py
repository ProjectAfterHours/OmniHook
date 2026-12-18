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


# ── Dialer ───────────────────────────────────────────────────────────────────

def test_dialer_formats_and_calls(shell, qapp):
    w, st, store, rec = shell
    connect(st)
    d = w.pages["dialer"]
    for ch in "13305550101":
        d.keypad.digit.emit(ch)
    assert d.field.text() == "1 (330) 555-0101"
    assert "Will dial +1 330-555-0101" in d._hint.text()
    assert d._match_name.text() == "Alice Anders"
    d._call.click()
    assert rec["dial_requested"] == [("13305550101",)]
    assert d.field.text() == ""


def test_dialer_emergency_hint_and_disabled_when_disconnected(shell):
    w, st, *_ = shell
    d = w.pages["dialer"]
    d.set_number("911")
    assert "Emergency" in d._hint.text()
    assert not d._call.isEnabled()
    assert "Connect your phone" in d._status.text()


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
    assert card.status.text() == "Connected · HD voice"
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

def test_shell_window_has_classic_controller_interface():
    from ui.main_window import MainWindow
    from ui.shell.main_window import ShellWindow
    used = ["apply_theme", "on_connecting", "on_connected", "on_disconnected", "on_bt_powered",
            "on_sync_started", "on_sync_done", "set_devices", "on_dialling", "on_call_active",
            "on_call_ended", "add_missed_call", "clear_missed_calls", "set_muted",
            "set_audio_selection", "refresh_call_log", "refresh_contacts"]
    for name in used:
        assert callable(getattr(ShellWindow, name)), name
        assert callable(getattr(MainWindow, name)), name
    for sig in ("dial_requested", "sync_requested", "connect_requested", "disconnect_requested",
                "bt_power_on_requested", "bt_power_off_requested", "audio_output_changed",
                "audio_input_changed", "volume_changed", "ring_volume_changed",
                "mic_sensitivity_changed", "theme_changed", "hangup_requested", "mute_requested",
                "dtmf_requested", "mute_btn_clicked"):
        assert hasattr(ShellWindow, sig) and hasattr(MainWindow, sig), sig


def test_dialer_accepts_vanity_number(shell, qapp):
    w, st, store, rec = shell
    connect(st)
    d = w.pages["dialer"]
    d.field.setText("1-800-go-cisco")
    d.field.textEdited.emit("1-800-go-cisco")
    assert d.field.text() == "1-800-GO-CISCO"
    assert d._hint.text() == "Will dial +1 800-462-4726"
    d._call.click()
    assert rec["dial_requested"] == [("1-800-GO-CISCO",)]


def test_dialer_typed_letters_from_keyboard(shell, qapp):
    w, st, *_ = shell
    d = w.pages["dialer"]
    w.navigate("dialer")
    d.set_number("1800")
    d.setFocus()
    d.field.clearFocus()
    QTest.keyClicks(d, "g")              # page has focus: key goes to the number
    assert d._raw == "1800G"
    d.field.setText(d.field.text() + "o")  # field now has focus: typing edits it
    d.field.textEdited.emit(d.field.text())
    assert d._raw == "1800GO" and d.field.text() == "1800GO"
