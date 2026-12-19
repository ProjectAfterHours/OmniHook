"""Heavy start-up work waits for the phone to connect."""
from PyQt6.QtCore import QObject
from PyQt6.QtWidgets import QApplication
from PyQt6.QtTest import QTest

from core.services.startup import after_phone_connects
from core.state import AppState, Connection


_APP = []


def _app():
    if not _APP:                       # keep it alive: a dropped QApplication is destroyed
        _APP.append(QApplication.instance() or QApplication([]))
    return _APP[0]


def test_waits_for_the_phone_then_runs_once():
    _app()
    st, owner, ran = AppState(), QObject(), []
    after_phone_connects(st, lambda: ran.append(1), owner, settle_ms=50, fallback_ms=2000)
    QTest.qWait(150)
    assert ran == []                                   # phone still connecting
    st.set("connection", Connection.CONNECTED)
    QTest.qWait(150)
    assert ran == [1]
    st.set("connection", Connection.DISCONNECTED)
    st.set("connection", Connection.CONNECTED)
    QTest.qWait(150)
    assert ran == [1]                                  # once only


def test_already_connected_and_no_phone_fallback():
    _app()
    st, owner, ran = AppState(), QObject(), []
    st.set("connection", Connection.CONNECTED)
    after_phone_connects(st, lambda: ran.append("now"), owner, settle_ms=30, fallback_ms=2000)
    QTest.qWait(100)
    assert ran == ["now"]
    st2, ran2 = AppState(), []
    after_phone_connects(st2, lambda: ran2.append("fallback"), owner, settle_ms=30, fallback_ms=80)
    QTest.qWait(200)
    assert ran2 == ["fallback"]
