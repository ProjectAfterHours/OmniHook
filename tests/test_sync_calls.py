"""A call stops a contact sync in progress, and the sync finishes after it."""
import types
from unittest.mock import MagicMock

from core.app import HandsFreeApp
from core.state import AppState, CallInfo, CallPhase
from bluetooth.pbap_client import PBAPClient


def _app(**kw):
    st = AppState()
    a = types.SimpleNamespace(_state=st, _current_device_path="/dev/A", _bridge=MagicMock(),
                              SYNC_AFTER_CALL_S=0.0, **kw)
    a._stop_sync_for_call = lambda: HandsFreeApp._stop_sync_for_call(a)
    return a


def test_call_start_cancels_the_running_sync():
    client = MagicMock(cancelled=False)
    a = _app(_pbap_client=client)
    a._state.set("call", CallInfo(phase=CallPhase.DIALING, number="+15555550100"))
    HandsFreeApp._on_call_state_for_sync(a, "call")
    client.cancel.assert_called_once()


def test_sync_runs_again_after_the_call(monkeypatch):
    import threading
    ran = []
    a = _app(_sync_after_call=True)
    a._pbap_sync_thread = lambda p: ran.append(p)
    a._state.set("call", CallInfo())                      # call over
    HandsFreeApp._on_call_state_for_sync(a, "call")
    for t in threading.enumerate():
        if isinstance(t, threading.Timer):
            t.join(1)
    assert ran == ["/dev/A"] and a._sync_after_call is False


def test_no_rerun_when_nothing_was_paused():
    a = _app(_sync_after_call=False)
    a._pbap_sync_thread = MagicMock()
    HandsFreeApp._on_call_state_for_sync(a, "call")
    a._pbap_sync_thread.assert_not_called()


def test_paused_sync_marks_rerun_and_clears_running():
    a = _app()
    HandsFreeApp._sync_paused_for_call(a)
    assert a._sync_after_call is True
    a._bridge.sig_sync_paused.emit.assert_called_once()


def test_client_cancel_stops_the_transfer_wait(monkeypatch):
    c = PBAPClient()
    monkeypatch.setattr(c, "disconnect", lambda: None)
    monkeypatch.setattr(c, "_get_session_bus", lambda: MagicMock())
    c.cancel()
    try:
        c._wait_for_transfer("/t", "/nonexistent", timeout=2)
    except RuntimeError as e:
        assert "call" in str(e)
    else:
        raise AssertionError("expected the wait to stop")
