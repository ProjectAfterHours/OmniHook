"""SLC: response tracking, AT+CLCC collection, call-waiting safety."""
import socket

from bluetooth.slc import CallState, SLCConnection, SLCState


class _Sock:
    def __init__(self):
        self.sent = []

    def settimeout(self, t):
        pass

    def sendall(self, data):
        self.sent.append(data.decode().strip())


def make(**kw):
    s = _Sock()
    slc = SLCConnection(sock=s, device_path="/dev/x", **kw)
    slc._indicator_map = {1: "call", 2: "callsetup", 3: "callheld", 4: "signal", 5: "battchg"}
    slc._state = SLCState.ESTABLISHED
    return slc, s


def test_responses_matched_in_order():
    slc, s = make()
    got = []
    slc.send_tracked("AT+VTS=1", lambda ok, lines: got.append(("vts", ok)))
    slc.chld("2", lambda ok, lines: got.append(("chld", ok)))
    slc._dispatch("OK")
    slc._dispatch("ERROR")
    assert got == [("vts", True), ("chld", False)]
    assert s.sent == ["AT+VTS=1", "AT+CHLD=2"]


def test_untracked_commands_keep_count():
    slc, _ = make()
    got = []
    slc._send("AT+CIND?")                       # keepalive, nobody waits
    slc.query_calls(lambda ok, lines: got.append((ok, lines)))
    slc._dispatch("+CIND: 1,0,0,4,3")
    slc._dispatch("OK")                         # answers AT+CIND?
    assert got == []
    slc._dispatch('+CLCC: 1,0,0,0,0,"18004624726",129')
    slc._dispatch('+CLCC: 2,1,1,0,0,"3305550123",129')
    slc._dispatch("OK")
    assert got == [(True, ['+CLCC: 1,0,0,0,0,"18004624726",129',
                           '+CLCC: 2,1,1,0,0,"3305550123",129'])]


def test_clcc_error_reports_failure_without_rows():
    slc, _ = make()
    got = []
    slc.query_calls(lambda ok, lines: got.append((ok, lines)))
    slc._dispatch("+CME ERROR: 3")
    assert got == [(False, [])]


def test_handshake_ccwa_ok_is_counted():
    slc, _ = make()
    slc._sent, slc._done = 1, 0                 # as on entering ESTABLISHED
    got = []
    slc.chld("3", lambda ok, lines: got.append(ok))
    slc._dispatch("OK")                         # AT+CCWA=1's OK
    assert got == []
    slc._dispatch("OK")
    assert got == [True]


def test_ring_during_active_call_is_waiting_not_new_session():
    events, rings, ended = [], [], []
    slc, _ = make(on_call_event=lambda k, d: events.append(k), on_ring=rings.append,
                  on_call_ended=lambda: ended.append(1))
    slc._call_state = CallState.ACTIVE
    slc._dispatch("RING")
    slc._dispatch('+CLIP: "3305550123",129')
    slc._dispatch('+CCWA: "3305550123",129')
    assert slc._call_state == CallState.ACTIVE and rings == []
    assert events == ["ring_waiting", "clip", "ccwa"]
    slc._handle_ciev({"index": 2, "value": 0})  # waiting call declined
    assert ended == [] and slc._call_state == CallState.ACTIVE


def test_failed_second_outgoing_call_keeps_first_call():
    ended = []
    slc, _ = make(on_call_ended=lambda: ended.append(1))
    slc._call_state = CallState.ACTIVE
    slc._handle_ciev({"index": 2, "value": 2})   # dialing the added caller
    slc._handle_ciev({"index": 2, "value": 3})
    slc._handle_ciev({"index": 2, "value": 0})   # it failed / was rejected
    assert ended == [] and slc._call_state == CallState.ACTIVE
    slc._handle_ciev({"index": 1, "value": 0})   # all calls over
    assert ended == [1]


def test_call_indicators_reported_as_events():
    events = []
    slc, _ = make(on_call_event=lambda k, d: events.append((k, d)))
    slc._handle_ciev({"index": 3, "value": 1})
    assert events == [("ciev", {"name": "callheld", "value": 1})]


def test_clip_with_phone_name_reports_caller_name():
    events = []
    slc, _ = make(on_call_event=lambda k, d: events.append((k, d)), on_ring=lambda n: None)
    slc._call_state = CallState.INCOMING
    slc._dispatch('+CLIP: "+13305550101",145,,,"Pat Example"')
    assert ("caller_name", {"number": "+13305550101", "name": "Pat Example"}) in events
