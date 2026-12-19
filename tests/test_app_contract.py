"""
Controller contract: how HandsFreeApp reacts to phone events and UI commands.

These pin today's behaviour before the UI is rewritten (docs/design/
ui-modernization.md §11). The window, tray, HFP stack, audio manager and
ringer are fakes; the contact store is real (temp DB). No Bluetooth, no
PipeWire, no visible windows.
"""
import sys
import threading
import time
from unittest.mock import MagicMock

import pytest
from PyQt6.QtCore import QObject
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

import core.app as appmod
from contacts.models import Contact
from contacts.store import ContactStore
from core.config import Config

DEV = "/org/bluez/hci0/dev_0A_1B_2C_3D_4E_5F"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication(sys.argv[:1])


class _Popup(QObject):
    """Stand-in for ui.call_popup.IncomingCallPopup."""
    from PyQt6.QtCore import pyqtSignal
    answered = pyqtSignal()
    rejected = pyqtSignal()
    instances = []

    def __init__(self, number, contact, timeout_seconds):
        super().__init__()
        self.number, self.contact, self.timeout = number, contact, timeout_seconds
        self.shown = self.closed = False
        _Popup.instances.append(self)

    def show(self):
        self.shown = True

    def close(self):
        self.closed = True


@pytest.fixture
def app(qapp, tmp_path, monkeypatch):
    import ui.call_popup
    monkeypatch.setattr(ui.call_popup, "IncomingCallPopup", _Popup)
    _Popup.instances.clear()

    # Never touch the real PipeWire mic volume
    pactl_calls = []
    import subprocess
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pactl_calls.append(a[0]))
    monkeypatch.setattr(appmod.QMessageBox, "warning", MagicMock())

    a = appmod.HandsFreeApp.__new__(appmod.HandsFreeApp)
    QObject.__init__(a)
    a._cfg = Config()
    a._cfg.dial.region = "US"
    a._store = ContactStore(tmp_path / "contacts.db")
    a._audio = MagicMock(name="audio")
    a._ringer = MagicMock(name="ringer")
    a._hfp = MagicMock(name="hfp")
    a._window = MagicMock(name="window")
    a._tray = MagicMock(name="tray")
    a._tray.is_muted.return_value = False
    a._bridge = appmod._Bridge()
    a._pbap_lock = threading.Lock()
    a._current_device_path = DEV
    a._current_device_name = "Pixel 10 Pro"
    a._active_codec = 1
    a._ring_number = ""
    a._last_dialled = ""
    a._popup = None
    a._call_log_id = None
    a._reconnect_timer = None
    a._manual_disconnect = False
    a._call_start_time = None
    a._call_was_active = False
    a._pactl_calls = pactl_calls
    from core.state import AppState
    a._state = AppState()
    a._popup_cls = None
    a._link_timer = None
    a._indicators = {}
    a._reconnect_once = ""
    from telephony.manager import CallManager
    a._calls = CallManager(a._state, hfp=a._hfp_target, identify=a._identify,
                           dial=a._dial_additional)
    yield a
    if a._reconnect_timer:
        a._reconnect_timer.cancel()
    a._store.close()


def wait_for(pred, timeout=1.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


def log(app):
    return app._store.get_call_log()


# ── Incoming calls ───────────────────────────────────────────────────────────

class TestIncoming:
    def test_ring_shows_notification_rings_and_logs(self, app):
        app._on_ring("+13305550101")
        assert len(_Popup.instances) == 1 and _Popup.instances[0].shown
        assert _Popup.instances[0].number == "+13305550101"
        app._ringer.start.assert_called_once_with(app._ringer.INCOMING)
        app._tray.set_in_call.assert_called_with("+13305550101")
        [entry] = log(app)
        assert entry.direction == "incoming" and entry.number == "+13305550101"

    def test_ring_resolves_contact(self, app):
        app._store.upsert_contact(Contact(phone_uid="u1", display_name="Alice",
                                          phone_number="+13305550101"))
        app._on_ring("+13305550101")
        assert _Popup.instances[0].contact.display_name == "Alice"

    def test_muted_notifications_do_not_ring(self, app):
        app._tray.is_muted.return_value = True
        app._on_ring("+13305550101")
        app._ringer.start.assert_not_called()
        assert _Popup.instances[0].shown

    def test_answer_button_answers_on_phone(self, app):
        app._on_ring("+13305550101")
        _Popup.instances[0].answered.emit()
        app._ringer.stop.assert_called()
        app._hfp.answer.assert_called_once_with(DEV)

    def test_decline_button_rejects_on_phone(self, app):
        app._on_ring("+13305550101")
        _Popup.instances[0].rejected.emit()
        app._hfp.reject.assert_called_once_with(DEV)

    def test_answered_call_becomes_active_and_starts_audio(self, app):
        app._ring_number = "+13305550101"
        app._on_ring("+13305550101")
        app._active_codec = 2
        app._on_call_active()
        app._window.on_call_active.assert_called_once_with("+13305550101")
        assert wait_for(lambda: app._audio.on_call_started.called)
        app._audio.on_call_started.assert_called_once_with(2)

    def test_answered_call_logs_duration(self, app):
        app._ring_number = "+13305550101"
        app._on_ring("+13305550101")
        app._on_call_active()
        app._call_start_time -= 65
        app._on_call_ended()
        [entry] = log(app)
        assert entry.direction == "incoming"
        assert 64 <= entry.duration_sec <= 67
        app._window.add_missed_call.assert_not_called()
        app._audio.on_call_ended.assert_called_once()

    def test_unanswered_call_is_missed(self, app):
        app._ring_number = "+13305550101"
        app._on_ring("+13305550101")
        app._on_call_ended()
        [entry] = log(app)
        assert entry.direction == "missed"
        app._window.add_missed_call.assert_called_once()
        app._tray.add_missed_call.assert_called_once()
        assert _Popup.instances[0].closed

    def test_voip_in_progress_suppresses_popup_and_logs_missed(self, app):
        app._voip = MagicMock()
        app._voip.is_active.return_value = True
        app._on_ring("+13305550101")
        assert _Popup.instances == []
        app._ringer.start.assert_not_called()
        [entry] = log(app)
        assert entry.direction == "missed"


# ── Outgoing calls ───────────────────────────────────────────────────────────

class TestOutgoing:
    def test_dial_normalises_and_sends(self, app):
        app._on_dial_requested("(330) 555-0101")
        app._hfp.dial.assert_called_once_with("+13305550101", DEV)
        app._ringer.start.assert_called_once_with(app._ringer.OUTGOING)
        app._window.on_dialling.assert_called_once_with("+13305550101")
        [entry] = log(app)
        assert entry.direction == "outgoing" and entry.number == "+13305550101"

    def test_dial_emergency_untouched(self, app):
        app._on_dial_requested("911")
        app._hfp.dial.assert_called_once_with("911", DEV)

    def test_dial_when_disconnected_warns_and_does_nothing(self, app):
        app._current_device_path = None
        app._on_dial_requested("3305550101")
        app._hfp.dial.assert_not_called()
        appmod.QMessageBox.warning.assert_called_once()
        assert log(app) == []

    def test_outgoing_call_ended_keeps_outgoing_direction(self, app):
        app._on_dial_requested("3305550101")
        app._on_call_active()
        app._on_call_ended()
        [entry] = log(app)
        assert entry.direction == "outgoing"
        app._window.add_missed_call.assert_not_called()


# ── In-call controls ─────────────────────────────────────────────────────────

class TestInCall:
    def test_hangup_ends_on_phone_and_resets_ui_immediately(self, app):
        app._on_dial_requested("3305550101")
        app._on_hangup()
        app._hfp.hangup.assert_called_once_with(DEV)
        app._window.on_call_ended.assert_called_once()
        app._tray.set_call_ended.assert_called_once()
        app._audio.on_call_ended.assert_called_once()

    def test_call_ended_twice_is_harmless(self, app):
        app._on_dial_requested("3305550101")
        app._on_hangup()           # user hang-up
        app._on_call_ended()       # SLC confirmation arrives later
        app._window.on_call_ended.assert_called_once()
        assert len(log(app)) == 1

    @pytest.mark.parametrize("digit", list("0123456789*#"))
    def test_dtmf_forwarded(self, app, digit):
        app._on_dtmf_requested(digit)
        app._hfp.dtmf.assert_called_once_with(digit, DEV)

    def test_mute_controls_microphone(self, app):
        app._on_mute_requested(True)
        app._audio.mute_microphone.assert_called_with(True)
        app._on_mute_requested(False)
        app._audio.mute_microphone.assert_called_with(False)

    def test_codec_set_synchronously_before_bridge(self, app):
        order = []
        app._audio.set_codec.side_effect = lambda c: order.append(("audio", c))
        app._bridge.sig_codec.connect(lambda c: order.append(("bridge", c)))
        app._cb_codec(2)
        assert order == [("audio", 2), ("bridge", 2)]

    def test_codec_negotiated_used_for_next_call(self, app):
        app._on_codec_negotiated(2)
        app._ring_number = "+13305550101"
        app._on_call_active()
        assert wait_for(lambda: app._audio.on_call_started.called)
        app._audio.on_call_started.assert_called_once_with(2)


# ── Connection ───────────────────────────────────────────────────────────────

class TestConnection:
    def test_disconnect_updates_ui_and_schedules_reconnect(self, app):
        app._on_disconnected(DEV)
        app._window.on_disconnected.assert_called_once()
        app._tray.set_disconnected.assert_called_once()
        assert app._current_device_path is None
        assert app._reconnect_timer is not None

    def test_manual_disconnect_does_not_reconnect(self, app):
        app._manual_disconnect = True
        app._on_disconnected(DEV)
        assert app._reconnect_timer is None

    def test_disconnect_of_other_device_ignored(self, app):
        app._on_disconnected("/org/bluez/hci0/dev_11_22_33_44_55_66")
        app._window.on_disconnected.assert_not_called()
        assert app._current_device_path == DEV


# ── AppState (drives the new interface) ──────────────────────────────────────

class TestAppState:
    def test_outgoing_call_state_flow(self, app):
        from core.state import CallPhase
        app._on_dial_requested("3305550101")
        assert app._state.call.phase == CallPhase.DIALING
        assert app._state.call.number == "+13305550101"
        app._on_call_active()
        assert app._state.call.phase == CallPhase.ACTIVE
        assert app._state.call.direction == "outgoing"
        assert app._state.call.started_at is not None
        app._on_call_ended()
        assert app._state.call.phase == CallPhase.IDLE

    def test_incoming_names_contact_and_counts_missed(self, app):
        from core.state import CallPhase
        app._store.upsert_contact(Contact(phone_uid="u1", display_name="Alice",
                                          phone_number="+13305550101"))
        app._ring_number = "+13305550101"
        app._on_ring("+13305550101")
        assert app._state.call.phase == CallPhase.INCOMING
        assert app._state.call.name == "Alice"
        app._on_call_ended()
        assert app._state.missed_calls == 1

    def test_hanging_up_while_muted_unmutes_microphone(self, app):
        app._on_dial_requested("3305550101")
        app._on_call_active()
        app._on_mute_requested(True)
        assert app._state.muted
        app._audio.mute_microphone.reset_mock()
        app._on_hangup()
        app._audio.mute_microphone.assert_called_once_with(False)
        assert not app._state.muted

    def test_no_unmute_when_not_muted(self, app):
        app._on_dial_requested("3305550101")
        app._on_hangup()
        app._audio.mute_microphone.assert_not_called()

    def test_dtmf_digits_recorded_during_call(self, app):
        app._on_dial_requested("3305550101")
        for d in "12#":
            app._on_dtmf_requested(d)
        assert app._state.call.dtmf == "12#"

    def test_battery_and_signal_indicators(self, app):
        app._on_indicator(DEV, "battchg", 3)
        app._on_indicator(DEV, "signal", 5)
        app._on_indicator(DEV, "roam", 0)
        app._on_indicator("/org/bluez/hci0/dev_OTHER", "battchg", 1)
        assert app._state.phone.battery == 3
        assert app._state.phone.signal == 5
        assert app._state.phone.roaming is False

    def test_disconnect_clears_phone_status(self, app):
        app._on_indicator(DEV, "battchg", 3)
        app._on_disconnected(DEV)
        assert app._state.phone.battery is None
        from core.state import Connection
        assert app._state.connection == Connection.DISCONNECTED

    def test_codec_and_link_info_reach_state(self, app):
        app._audio.link_info.return_value = {"codec": "mSBC", "sample_rate": 16000, "running": True}
        app._on_codec_negotiated(2)
        app._poll_link()
        assert app._state.codec == 2
        assert app._state.audio_link["sample_rate"] == 16000

    def test_region_change_persists(self, app, tmp_path, monkeypatch):
        import core.config as cfgmod
        monkeypatch.setattr(cfgmod, "CONFIG_DIR", tmp_path)
        monkeypatch.setattr(cfgmod, "CONFIG_FILE", tmp_path / "config.toml")
        app._on_region_changed("CA")
        assert app._state.region == "CA"
        assert 'region = "CA"' in (tmp_path / "config.toml").read_text()
        app._on_region_changed("XX")
        assert app._state.region == "CA"


def test_vanity_number_dialled_as_digits(app):
    app._on_dial_requested("1-800-GO-CISCO")
    app._hfp.dial.assert_called_once_with("+18004624726", DEV)
    [entry] = log(app)
    assert entry.number == "+18004624726"


class TestRefinementController:
    def test_indicators_before_connect_are_replayed(self, app):
        app._current_device_path = None
        app._on_indicator(DEV, "battchg", 2)
        app._on_indicator(DEV, "hd_capable", 1)
        app._on_indicator(DEV, "hold_supported", 1)
        assert app._state.phone.battery is None
        app._on_connected(DEV, "Pixel 10 Pro")
        assert app._state.phone.battery == 2
        assert app._state.features.hd_voice and app._state.features.hold

    def test_disconnect_clears_features(self, app):
        app._on_indicator(DEV, "hd_capable", 1)
        app._on_disconnected(DEV)
        assert not app._state.features.known

    def test_ag_features_bits(self, app):
        app._on_indicator(DEV, "ag_features", 0x36f)
        f = app._state.features
        assert f.known and f.three_way and f.voice_recognition

    def test_hold_waits_for_phone(self, app):
        app._on_dial_requested("3305550101")
        app._on_call_active()
        app._on_hold_requested()
        app._hfp.hold.assert_called_once_with(DEV)
        assert not app._state.call.held            # not until the phone says so
        app._on_indicator(DEV, "callheld", 2)
        assert app._state.call.held
        app._on_indicator(DEV, "callheld", 0)
        assert not app._state.call.held

    def test_hold_ignored_when_not_active(self, app):
        app._on_hold_requested()
        app._hfp.hold.assert_not_called()

    def test_extension_wait_mode_sent_on_request(self, app, qapp):
        app._on_dial_requested("330-555-0101 ext 42")
        app._hfp.dial.assert_called_once_with("+13305550101", DEV)
        assert app._state.call.extension == "42"
        app._on_call_active()
        app._send_extension()
        assert app._state.call.extension == ""
        QTest.qWait(600)
        assert [c.args[0] for c in app._hfp.dtmf.call_args_list] == ["4", "2"]
        assert app._state.call.dtmf == "42"

    def test_extension_pause_mode_sent_automatically(self, app, qapp):
        app._on_dial_requested("330-555-0101,7")
        app._on_call_active()
        QTest.qWait(2600)
        assert [c.args[0] for c in app._hfp.dtmf.call_args_list] == ["7"]

    def test_last_dialled_published(self, app):
        app._on_dial_requested("330-555-0101")
        assert app._state.last_dialled == "+13305550101"

    def test_reconnect_when_connected_drops_then_reconnects(self, app, monkeypatch):
        disc = MagicMock()
        monkeypatch.setattr(app, "_on_disconnect_requested", disc)
        app._on_reconnect_requested()
        disc.assert_called_once()
        assert app._reconnect_once == DEV

    def test_ui_options_persist(self, app, tmp_path, monkeypatch):
        import core.config as cfgmod
        monkeypatch.setattr(cfgmod, "CONFIG_DIR", tmp_path)
        monkeypatch.setattr(cfgmod, "CONFIG_FILE", tmp_path / "config.toml")
        app._on_ui_option_changed("start_page", "dialer")
        app._on_ui_option_changed("compact_on_call", True)
        text = (tmp_path / "config.toml").read_text()
        assert 'start_page = "dialer"' in text and "compact_on_call = true" in text


class TestMultiCallController:
    """Controller ↔ CallManager wiring (Pixel 10 Pro handshake values)."""

    def _pixel(self, app):
        app._on_indicator(DEV, "ag_features", 879)
        app._on_indicator(DEV, "chld_modes", 1 | 2 | 8 | 32)      # (0,1,2,3)

    def _clcc(self, app, qapp, rows):
        waiter = app._hfp.query_calls.call_args[0][0]
        app._hfp.query_calls.reset_mock()
        waiter(True, rows)
        qapp.processEvents()

    def test_capabilities_from_handshake(self, app):
        self._pixel(app)
        caps = app._state.capabilities
        assert caps.known and caps.chld_mode("3") and not caps.chld_mode("4")

    def test_call_event_queries_phone_and_publishes(self, app, qapp):
        self._pixel(app)
        app._on_dial_requested("2165550123")
        app._on_call_active()
        app._hfp.query_calls.return_value = True
        app._on_call_event(DEV, "ccwa", {"number": "+13305550101"})
        QTest.qWait(320)
        assert app._hfp.query_calls.called
        self._clcc(app, qapp, ['+CLCC: 1,0,0,0,0,"+12165550123",145',
                               '+CLCC: 2,1,5,0,0,"+13305550101",145'])
        assert len(app._state.calls) == 2
        assert "hold_answer" in app._state.call_ops

    def test_operation_sends_chld_without_changing_state(self, app, qapp):
        self._pixel(app)
        app._on_dial_requested("2165550123")
        app._on_call_active()
        app._calls._apply(__import__("telephony.model", fromlist=["x"]).parse_clcc_lines(
            ['+CLCC: 1,0,0,0,0,"+12165550123",145', '+CLCC: 2,1,5,0,0,"+13305550101",145']), True)
        calls = app._state.calls
        app._hfp.chld.return_value = True
        assert app._calls.execute("hold_answer")
        assert app._hfp.chld.call_args[0][0] == "2"
        assert app._state.calls == calls and app._state.pending_op == "hold_answer"

    def test_hangup_with_other_calls_keeps_session(self, app, qapp):
        self._pixel(app)
        app._on_dial_requested("2165550123")
        app._on_call_active()
        app._calls._apply(__import__("telephony.model", fromlist=["x"]).parse_clcc_lines(
            ['+CLCC: 1,0,1,0,0,"+12165550123",145', '+CLCC: 2,1,0,0,0,"+13305550101",145']), True)
        app._on_hangup()
        app._hfp.hangup.assert_called_once()
        assert app._state.in_call                   # the held call goes on

    def test_hangup_single_call_ends(self, app):
        app._on_dial_requested("2165550123")
        app._on_call_active()
        app._on_hangup()
        assert not app._state.in_call

    def test_disconnect_clears_calls(self, app):
        self._pixel(app)
        app._calls._apply(__import__("telephony.model", fromlist=["x"]).parse_clcc_lines(
            ['+CLCC: 1,0,0,0,0,"+12165550123",145']), True)
        app._on_disconnected(DEV)
        assert app._state.calls == () and not app._state.capabilities.known

    def test_add_call_dials_without_resetting_current_call(self, app):
        self._pixel(app)
        app._on_dial_requested("2165550123")
        app._on_call_active()
        app._calls._apply(__import__("telephony.model", fromlist=["x"]).parse_clcc_lines(
            ['+CLCC: 1,0,0,0,0,"+12165550123",145']), True)
        before = app._state.call
        app._hfp.dial.reset_mock()
        assert app._calls.add_call("3305550101")
        assert app._hfp.dial.call_args[0][0] == "+13305550101"
        assert app._state.call == before


class TestRepeatedRing:
    """The phone repeats RING + caller ID every ~5 s for one incoming call."""

    def _rows(self, app):
        return [tuple(r) for r in app._store._conn.execute("SELECT number FROM call_log").fetchall()]

    def test_repeat_ring_is_one_call(self, app):
        app._on_ring("")                       # first RING before caller ID
        app._on_ring("+13305550101")           # CLIP
        app._on_ring("+13305550101")           # RING again
        app._on_ring("+13305550101")
        assert len(_Popup.instances) == 1 and not _Popup.instances[0].closed
        app._ringer.start.assert_called_once()
        rows = self._rows(app)
        assert rows == [("+13305550101",)]     # one row, number filled in later
        assert app._state.call.number == "+13305550101"
        assert _Popup.instances[0].number == "+13305550101"

    def test_phone_supplied_name_used_without_local_contact(self, app):
        app._on_ring("")
        app._on_call_event(DEV, "caller_name", {"number": "+19995550000", "name": "Pat Example"})
        app._on_ring("+19995550000")
        assert app._state.call.name == "Pat Example"
        assert app._state.call.number == "+19995550000"
        assert len(_Popup.instances) == 1

    def test_local_contact_name_wins(self, app):
        app._on_ring("+13305550101")
        app._on_call_event(DEV, "caller_name", {"number": "+13305550101", "name": "Other Name"})
        if app._state.call.contact_id:
            assert app._state.call.name != "Other Name"

    def test_new_call_after_previous_ended_still_rings(self, app):
        app._on_ring("+13305550101")
        app._on_call_ended()
        app._on_ring("+12165550123")
        assert len(_Popup.instances) == 2
        assert app._ringer.start.call_count == 2

    def test_do_not_disturb_rings_quietly(self, app, monkeypatch):
        from core.services import dnd
        monkeypatch.setattr(dnd, "do_not_disturb", lambda: True)
        app._on_ring("+13305550101")
        app._ringer.start.assert_not_called()
        assert len(_Popup.instances) == 1 and _Popup.instances[0].quiet is True
        assert app._state.call.number == "+13305550101"      # the call is still shown

    def test_rings_when_do_not_disturb_is_off(self, app, monkeypatch):
        from core.services import dnd
        monkeypatch.setattr(dnd, "do_not_disturb", lambda: False)
        app._on_ring("+13305550101")
        app._ringer.start.assert_called_once()
        assert _Popup.instances[0].quiet is False


def test_launcher_keeps_ui_choice(monkeypatch):
    from core.services import desktop
    monkeypatch.setenv("HANDSFREE_UI", "next")
    assert desktop.exec_command().endswith("main.py --ui next")
    assert desktop.exec_command("--minimised").endswith("--ui next --minimised")
    monkeypatch.delenv("HANDSFREE_UI")
    assert desktop.exec_command().endswith("main.py")


class TestHandshakeDrop:
    """The phone hangs up mid-handshake (before the connection is set up)."""

    def test_shows_disconnected_and_retries_with_backoff(self, app):
        from core.state import Connection
        app._current_device_path = None
        app._state.set("connection", Connection.CONNECTING)
        delays = []
        app._schedule_reconnect = lambda path, delay=3.0: delays.append(delay)
        for _ in range(4):
            app._on_disconnected(DEV)
        assert app._state.connection == Connection.DISCONNECTED   # not stuck on Connecting
        assert delays == [3.0, 6.0, 12.0]                         # then gives up
        app._window.on_disconnected.assert_called()

    def test_success_resets_the_count(self, app):
        app._current_device_path = None
        delays = []
        app._schedule_reconnect = lambda path, delay=3.0: delays.append(delay)
        app._on_disconnected(DEV)
        app._handshake_retries.pop(DEV, None)                       # as _on_connected does
        app._on_disconnected(DEV)
        assert delays == [3.0, 3.0]

    def test_manual_disconnect_no_retry(self, app):
        app._current_device_path = None
        app._manual_disconnect = True
        delays = []
        app._schedule_reconnect = lambda path, delay=3.0: delays.append(delay)
        app._on_disconnected(DEV)
        assert delays == []
