"""Multi-call model: CLCC parsing, registry reconciliation, operations, manager."""
import sys

import pytest
from PyQt6.QtWidgets import QApplication

from telephony.capabilities import Capabilities, available_operations, chld_mask, chld_modes
from telephony.model import CallStatus, parse_clcc, parse_clcc_lines
from telephony.registry import CallRegistry

PIXEL = Capabilities.from_handshake(879, ["0", "1", "2", "3"])     # captured from the Pixel 10 Pro
FULL = Capabilities.from_handshake(879 | 128, ["0", "1", "1x", "2", "2x", "3", "4"])


def clcc(idx, stat, number="", dirn=0, mpty=0):
    return f'+CLCC: {idx},{dirn},{stat},0,{mpty},"{number}",129'


# ── parsing ──
def test_parse_clcc_full_and_minimal():
    e = parse_clcc('+CLCC: 2,1,5,0,0,"+13305550123",145')
    assert (e.index, e.direction, e.status, e.number, e.number_type) == \
        (2, "incoming", CallStatus.WAITING, "+13305550123", 145)
    e = parse_clcc("+CLCC: 1,0,0,0,1")
    assert e.number == "" and e.multiparty


@pytest.mark.parametrize("bad", ["+CLCC: x", "+CLCC: 1,0,9,0,0", "garbage"])
def test_malformed_rows_rejected(bad):
    assert parse_clcc(bad) is None
    assert parse_clcc_lines([clcc(1, 0, "1"), bad]) is None


def test_chld_mask_roundtrip():
    assert chld_modes(chld_mask(["0", "1", "2", "3"])) == ["0", "1", "2", "3"]
    assert "1x" in chld_modes(chld_mask(["11", "12"]))


def test_pixel_capabilities():
    assert PIXEL.three_way and PIXEL.call_list and not PIXEL.per_call_control
    assert PIXEL.chld_mode("3") and not PIXEL.chld_mode("4") and not PIXEL.chld_mode("1x")


# ── registry ──
def entries(*rows):
    return parse_clcc_lines(list(rows))


def test_session_ids_stable_across_status_changes():
    r = CallRegistry()
    r.reconcile(entries(clcc(1, 0, "111")), 0)
    sid = r.calls[0].session_id
    r.reconcile(entries(clcc(1, 1, "111"), clcc(2, 5, "222", dirn=1)), 1)
    assert r.calls[0].session_id == sid and r.calls[0].status == CallStatus.HELD
    assert r.calls[1].status == CallStatus.WAITING


def test_reused_index_is_a_new_call():
    r = CallRegistry()
    r.reconcile(entries(clcc(1, 0, "111"), clcc(2, 1, "222")), 0)
    first = {c.number: c.session_id for c in r.calls}
    r.reconcile(entries(clcc(2, 0, "222")), 1)                   # call 1 ended
    _, _, ended = r.reconcile(entries(clcc(1, 5, "333", dirn=1), clcc(2, 0, "222")), 2)
    assert first["222"] == r.calls[1].session_id
    assert r.calls[0].number == "333" and r.calls[0].session_id != first["111"]
    assert ended == []


def test_connected_call_never_becomes_ringing_again():
    r = CallRegistry()
    r.reconcile(entries(clcc(1, 0, "")), 0)                      # number withheld
    sid = r.calls[0].session_id
    r.reconcile(entries(clcc(1, 4, "", dirn=0)), 1)
    assert r.calls[0].session_id != sid


def test_timer_starts_when_connected_and_first_sync_flagged():
    r = CallRegistry(lambda n: ("Alice", 7) if n == "111" else ("", None))
    r.reconcile(entries(clcc(1, 0, "111")), 100, first_sync=True)
    c = r.calls[0]
    assert c.name == "Alice" and c.contact_id == 7 and not c.started_known
    r.reconcile(entries(clcc(1, 0, "111"), clcc(2, 2, "222")), 105)
    assert r.calls[1].connected_at is None and r.calls[1].started_known
    r.reconcile(entries(clcc(1, 1, "111"), clcc(2, 0, "222")), 110)
    assert r.calls[1].duration(130) == 20 and r.calls[0].duration(130) == 30


def test_merge_marks_conference_and_end_removes():
    r = CallRegistry()
    r.reconcile(entries(clcc(1, 1, "111"), clcc(2, 0, "222")), 0)
    r.reconcile(entries(clcc(1, 0, "111", mpty=1), clcc(2, 0, "222", mpty=1)), 1)
    assert all(c.conference_id for c in r.calls)
    _, _, ended = r.reconcile(entries(), 2)
    assert len(ended) == 2 and r.calls == () and len(r.ended) == 2


# ── operations ──
def ops_for(caps, *rows):
    r = CallRegistry()
    r.reconcile(entries(*rows), 0)
    return available_operations(caps, r.calls), r


def test_waiting_call_on_pixel():
    ops, _ = ops_for(PIXEL, clcc(1, 0, "111"), clcc(2, 5, "222", dirn=1))
    assert set(ops) == {"hold_answer", "end_answer", "decline_waiting"}
    assert ops["decline_waiting"].enabled and ops["end_answer"].destructive


def test_decline_waiting_disabled_when_a_call_is_held():
    ops, _ = ops_for(PIXEL, clcc(1, 0, "111"), clcc(2, 1, "222"), clcc(3, 5, "333", dirn=1))
    assert not ops["decline_waiting"].enabled
    assert "also end the held call" in ops["decline_waiting"].reason


def test_active_and_held_on_pixel():
    ops, _ = ops_for(PIXEL, clcc(1, 1, "111"), clcc(2, 0, "222"))
    assert {"swap", "merge", "end_active", "end_held"} <= set(ops)
    assert "transfer" not in ops                                  # Pixel doesn't offer CHLD=4
    assert not ops["add_call"].enabled
    assert ops["end_held"].confirm


def test_single_active_and_single_held():
    ops, _ = ops_for(PIXEL, clcc(1, 0, "111"))
    assert set(ops) == {"hold", "add_call"} and ops["add_call"].enabled
    ops, _ = ops_for(PIXEL, clcc(1, 1, "111"))
    assert set(ops) == {"resume", "add_call"}


def test_outgoing_setup_offers_nothing_extra():
    ops, _ = ops_for(PIXEL, clcc(1, 1, "111"), clcc(2, 3, "222"))
    assert ops == {}


def test_per_call_ops_only_when_advertised():
    rows = (clcc(1, 0, "111", mpty=1), clcc(2, 0, "222", mpty=1))
    ops, r = ops_for(PIXEL, *rows)
    assert not any(k.startswith(("release:", "private:")) for k in ops)
    ops, r = ops_for(FULL, *rows)
    sid = r.calls[1].session_id
    assert ops[f"release:{sid}"].command == "AT+CHLD=12"
    assert ops[f"private:{sid}"].command == "AT+CHLD=22"


def test_unknown_capabilities_offer_nothing():
    ops, _ = ops_for(Capabilities(), clcc(1, 0, "111"))
    assert ops == {}


# ── manager ──
@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication(sys.argv[:1])


class FakeHfp:
    def __init__(self):
        self.clcc_waiters, self.chld_calls = [], []

    def query_calls(self, waiter, path):
        self.clcc_waiters.append(waiter)
        return True

    def chld(self, mode, waiter, path):
        self.chld_calls.append((mode, waiter))
        return True

    def send_tracked(self, cmd, waiter, path):
        return True


@pytest.fixture
def mgr(qapp):
    from core.state import AppState, CallInfo, CallPhase
    from telephony.manager import CallManager
    st = AppState()
    st.set("call", CallInfo(phase=CallPhase.ACTIVE, number="111", name="A", started_at=1.0))
    hfp = FakeHfp()
    dialled = []
    m = CallManager(st, hfp=lambda: (hfp, "/dev/x"), identify=lambda n: (f"name-{n}", None),
                    dial=dialled.append)
    m.set_capabilities(PIXEL)
    m.hfp, m.dialled = hfp, dialled
    return m


def reply(qapp, m, ok, rows):
    m.hfp.clcc_waiters.pop(0)(ok, rows)
    qapp.processEvents()


def test_manager_refreshes_and_publishes(qapp, mgr):
    from PyQt6.QtTest import QTest
    mgr.on_event("ccwa", {"number": "222"})
    mgr.on_event("clip", {"number": "222"})                      # debounced into one query
    QTest.qWait(320)
    assert len(mgr.hfp.clcc_waiters) == 1
    reply(qapp, mgr, True, [clcc(1, 0, "111"), clcc(2, 5, "222", dirn=1)])
    st = mgr.state
    assert [c.status for c in st.calls] == [CallStatus.ACTIVE, CallStatus.WAITING]
    assert "hold_answer" in st.call_ops


def test_manager_no_optimistic_change_and_pending(qapp, mgr):
    from PyQt6.QtTest import QTest
    mgr._apply(entries(clcc(1, 0, "111"), clcc(2, 5, "222", dirn=1)), True)
    before = mgr.state.calls
    assert mgr.execute("hold_answer")
    assert mgr.hfp.chld_calls[0][0] == "2"
    assert mgr.state.pending_op == "hold_answer" and mgr.state.calls == before
    assert not mgr.execute("end_answer")                         # one at a time
    mgr.hfp.chld_calls[0][1](True, [])
    qapp.processEvents()
    assert mgr.state.pending_op == ""
    QTest.qWait(320)
    reply(qapp, mgr, True, [clcc(1, 1, "111"), clcc(2, 0, "222", dirn=1)])
    assert mgr.state.call.number == "222" and mgr.state.call.name == "name-222"
    assert not mgr.state.call.held


def test_manager_rejected_op_reports_error(qapp, mgr):
    mgr._apply(entries(clcc(1, 0, "111"), clcc(2, 1, "222")), True)
    assert mgr.execute("merge")
    mgr.hfp.chld_calls[0][1](False, [])
    qapp.processEvents()
    assert mgr.state.pending_op == "" and "didn't allow" in mgr.state.call_error


def test_manager_refuses_unavailable_ops(qapp, mgr):
    mgr._apply(entries(clcc(1, 0, "111")), True)
    assert not mgr.execute("merge") and mgr.hfp.chld_calls == []
    mgr._apply(entries(clcc(1, 0, "111"), clcc(2, 1, "222"), clcc(3, 5, "333", dirn=1)), True)
    assert not mgr.execute("decline_waiting")                    # unsafe: would drop held call


def test_manager_timeout_clears_pending(qapp, mgr):
    mgr._op_timer.setInterval(30)
    mgr._apply(entries(clcc(1, 0, "111"), clcc(2, 1, "222")), True)
    mgr.execute("swap")
    from PyQt6.QtTest import QTest
    QTest.qWait(80)
    assert mgr.state.pending_op == "" and mgr.state.call_error == "No response from your phone"
    mgr.hfp.chld_calls[0][1](True, [])                           # late reply is ignored
    qapp.processEvents()
    assert mgr.state.call_error == "No response from your phone"


def test_manager_single_empty_reply_does_not_drop_calls(qapp, mgr):
    from PyQt6.QtTest import QTest
    mgr._apply(entries(clcc(1, 0, "111")), True)
    mgr._query()
    reply(qapp, mgr, True, [])
    assert len(mgr.state.calls) == 1                             # retried, not dropped
    QTest.qWait(600)
    reply(qapp, mgr, True, [clcc(1, 0, "111")])
    assert len(mgr.state.calls) == 1


def test_manager_call_indicator_zero_clears(qapp, mgr):
    mgr._apply(entries(clcc(1, 0, "111")), True)
    mgr.on_event("ciev", {"name": "call", "value": 0})
    assert mgr.state.calls == () and mgr.state.call_ops == {}


def test_manager_add_call(qapp, mgr):
    mgr._apply(entries(clcc(1, 0, "111")), True)
    assert mgr.add_call("3305550123") and mgr.dialled == ["3305550123"]
    mgr._apply(entries(clcc(1, 1, "111"), clcc(2, 0, "222")), True)
    assert not mgr.add_call("444")                               # two calls already
