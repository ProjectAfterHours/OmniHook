"""Tests for manual-disconnect reconnect suppression.

HandsFreeApp is a QObject subclass so we cannot instantiate it directly.
Instead we call the unbound methods with a MagicMock that provides only
the attributes each method actually touches.
"""
import types
import threading
from unittest.mock import MagicMock, patch

import pytest

from core.app import HandsFreeApp


def _app(**attrs):
    """Return a SimpleNamespace with the given attribute values.

    SimpleNamespace accepts any attribute (including underscore names),
    making it a clean stand-in for HandsFreeApp without needing Qt.
    """
    from core.state import AppState
    attrs.setdefault("_state", AppState())
    attrs.setdefault("_indicators", {})
    attrs.setdefault("_reconnect_once", "")
    attrs.setdefault("_calls", MagicMock())
    return types.SimpleNamespace(**attrs)


class TestManualDisconnectFlag:
    def _disconnected_app(self, **extra):
        return _app(
            _tray=MagicMock(),
            _window=MagicMock(),
            _reconnect_timer=None,
            **extra,
        )

    def test_reconnect_scheduled_on_unexpected_disconnect(self):
        """Disconnect not triggered by user → reconnect should fire."""
        scheduled = []
        app = self._disconnected_app(
            _current_device_path="/dev/AA",
            _current_device_name="MyPhone",
            _manual_disconnect=False,
            _schedule_reconnect=lambda p: scheduled.append(p),
        )

        HandsFreeApp._on_disconnected(app, "/dev/AA")

        assert "/dev/AA" in scheduled

    def test_reconnect_suppressed_after_manual_disconnect(self):
        """Disconnect triggered by user → reconnect must NOT fire."""
        scheduled = []
        app = self._disconnected_app(
            _current_device_path="/dev/AA",
            _current_device_name="MyPhone",
            _manual_disconnect=True,
            _schedule_reconnect=lambda p: scheduled.append(p),
        )

        HandsFreeApp._on_disconnected(app, "/dev/AA")

        assert scheduled == []

    def test_ignores_disconnect_for_other_device(self):
        """Disconnect for a device we're not connected to is silently ignored."""
        scheduled = []
        app = self._disconnected_app(
            _current_device_path="/dev/BB",
            _current_device_name="OtherPhone",
            _manual_disconnect=False,
            _schedule_reconnect=lambda p: scheduled.append(p),
        )

        HandsFreeApp._on_disconnected(app, "/dev/AA")

        assert scheduled == []
        assert app._current_device_path == "/dev/BB"

    def test_manual_flag_cleared_on_connect_request(self):
        """User clicking Connect resets the flag so future drops auto-reconnect."""
        app = _app(
            _manual_disconnect=True,
            _connect_device_thread=MagicMock(),
            _hfp=MagicMock(get_paired_devices=lambda: [
                {"path": "/dev/AA", "name": "MyPhone"}
            ]),
            _bridge=MagicMock(),
        )

        with patch("threading.Thread"):
            HandsFreeApp._on_connect_device_requested(app, "/dev/AA")

        assert app._manual_disconnect is False

    def test_reconnect_timer_cancelled_when_bt_turns_off(self):
        """Pending reconnect timer must be cancelled if adapter powers off."""
        timer = MagicMock()
        app = _app(_bridge=MagicMock(), _reconnect_timer=timer)

        HandsFreeApp._cb_bt_powered(app, False)

        timer.cancel.assert_called_once()
        assert app._reconnect_timer is None

    def test_no_crash_when_no_reconnect_timer_on_bt_off(self):
        app = _app(_bridge=MagicMock(), _reconnect_timer=None)
        HandsFreeApp._cb_bt_powered(app, False)  # must not raise

    def test_bt_powered_signal_emitted(self):
        bridge = MagicMock()
        app = _app(_bridge=bridge, _reconnect_timer=None)

        HandsFreeApp._cb_bt_powered(app, True)
        bridge.sig_bt_powered.emit.assert_called_once_with(True)

        HandsFreeApp._cb_bt_powered(app, False)
        bridge.sig_bt_powered.emit.assert_called_with(False)


class TestManualDisconnectResetOnAutoReconnect:
    def _connected_app(self):
        return types.SimpleNamespace(
            _manual_disconnect=True,
            _current_device_path=None,
            _current_device_name=None,
            _tray=MagicMock(),
            _window=MagicMock(),
            _cfg=MagicMock(),
            _store=MagicMock(count=lambda: 0),
            _refresh_devices=MagicMock(),
            _should_sync=MagicMock(return_value=False),
            _state=__import__("core.state", fromlist=["AppState"]).AppState(),
            _replay_indicators=MagicMock(),
            _indicators={},
            _reconnect_once="",
            _calls=MagicMock(),
        )

    def test_manual_disconnect_cleared_on_auto_reconnect(self):
        """Phone reconnecting autonomously must clear _manual_disconnect."""
        from core.app import HandsFreeApp

        app = self._connected_app()
        assert app._manual_disconnect is True

        HandsFreeApp._on_connected(app, "/dev/AA", "MyPhone")

        assert app._manual_disconnect is False

    def test_auto_reconnect_works_after_phone_reconnects(self):
        """After phone auto-reconnects, a subsequent drop must schedule reconnect."""
        from core.app import HandsFreeApp

        app = self._connected_app()
        HandsFreeApp._on_connected(app, "/dev/AA", "MyPhone")

        scheduled = []
        app._current_device_path = "/dev/AA"
        app._current_device_name = "MyPhone"
        app._schedule_reconnect = lambda p: scheduled.append(p)

        HandsFreeApp._on_disconnected(app, "/dev/AA")

        assert "/dev/AA" in scheduled


class TestAutoReconnectKeepsTrying:
    """BlueZ may say "connected" while the hands-free link never opens (the
    phone's Bluetooth just came back): auto-reconnect must try again."""

    def _app(self, **extra):
        attrs = dict(_current_device_path="", _manual_disconnect=False,
                     RECONNECT_TRIES=HandsFreeApp.RECONNECT_TRIES, RECONNECT_WAIT_S=0.0,
                     _reconnect_gen=1)
        attrs.update(extra)
        app = _app(**attrs)
        app.connects = []
        app._connect_device_thread = lambda p: app.connects.append(p)
        app.scheduled = []
        app._schedule_reconnect = lambda p, d=3.0, a=1: app.scheduled.append((d, a))
        return app

    def test_tries_again_when_the_link_does_not_open(self):
        app = self._app()
        HandsFreeApp._reconnect_device(app, "/dev/AA", 1, 1)
        assert app.connects == ["/dev/AA"] and app.scheduled == [(6.0, 2)]
        HandsFreeApp._reconnect_device(app, "/dev/AA", 5, 1)
        assert app.scheduled[-1] == (60.0, 6)             # then every minute

    def test_stops_when_connected_or_disconnected_by_hand(self):
        app = self._app(_current_device_path="/dev/AA")
        HandsFreeApp._reconnect_device(app, "/dev/AA", 1, 1)
        assert app.connects == [] and app.scheduled == []
        app = self._app(_manual_disconnect=True)
        HandsFreeApp._reconnect_device(app, "/dev/AA", 1, 1)
        assert app.connects == [] and app.scheduled == []

    def test_an_older_round_stands_down(self):
        app = self._app()
        HandsFreeApp._reconnect_device(app, "/dev/AA", 1, 0 + 7)   # gen 7 ≠ current 1
        assert app.connects == []

    def test_gives_up_after_the_last_try(self):
        app = self._app()
        HandsFreeApp._reconnect_device(app, "/dev/AA", HandsFreeApp.RECONNECT_TRIES, 1)
        assert app.connects == ["/dev/AA"] and app.scheduled == []


class TestConnectAtStartup:
    def _app(self, paired, known, **extra):
        attrs = dict(_current_device_path=None, _manual_disconnect=False,
                     _hfp=MagicMock(), _cfg=MagicMock())
        attrs.update(extra)
        app = _app(**attrs)
        app._hfp.get_paired_devices.return_value = [{"path": p} for p in paired]
        app._cfg.bluetooth.known_devices = [{"path": p, "name": p} for p in known]
        app.scheduled = []
        app._schedule_reconnect = lambda p, d=3.0, a=1: app.scheduled.append(p)
        return app

    def test_connects_to_the_last_phone_still_paired(self):
        app = self._app(paired=["/dev/A", "/dev/B"], known=["/dev/B", "/dev/A", "/dev/GONE"])
        HandsFreeApp._connect_at_startup(app)
        assert app.scheduled == ["/dev/A"]

    def test_nothing_when_already_connected_or_no_known_phone(self):
        app = self._app(paired=["/dev/A"], known=["/dev/A"], _current_device_path="/dev/A")
        HandsFreeApp._connect_at_startup(app)
        assert app.scheduled == []
        app = self._app(paired=["/dev/A"], known=[])
        HandsFreeApp._connect_at_startup(app)
        assert app.scheduled == []


def test_remember_device_keeps_the_latest_last(tmp_path, monkeypatch):
    import core.config as C
    monkeypatch.setattr(C, "CONFIG_DIR", tmp_path)
    cfg = C.Config()
    cfg.bluetooth.known_devices = []
    cfg.remember_device("/dev/A", "A", "a")
    cfg.remember_device("/dev/B", "B", "b")
    cfg.remember_device("/dev/A", "A", "a")
    assert [d["path"] for d in cfg.bluetooth.known_devices] == ["/dev/B", "/dev/A"]
