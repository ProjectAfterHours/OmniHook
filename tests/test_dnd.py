"""GNOME Do Not Disturb: incoming calls arrive quietly."""
import subprocess
import types

import pytest

from core.services import dnd


@pytest.fixture(scope="module")
def qapp():
    from PyQt6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("out,code,want", [("false\n", 0, True), ("true\n", 0, False),
                                           ("", 1, False)])
def test_reads_gnome_setting(monkeypatch, out, code, want):
    monkeypatch.setattr(dnd, "_gsettings", lambda: "/usr/bin/gsettings")
    seen = []

    def run(args, **kw):
        seen.append(args)
        return types.SimpleNamespace(returncode=code, stdout=out)
    monkeypatch.setattr(dnd.subprocess, "run", run)
    assert dnd.do_not_disturb() is want
    assert seen[0][1:] == ["get", "org.gnome.desktop.notifications", "show-banners"]


def test_off_without_gsettings(monkeypatch):
    monkeypatch.setattr(dnd, "_gsettings", lambda: None)
    assert dnd.do_not_disturb() is False


def test_off_when_gsettings_hangs(monkeypatch):
    monkeypatch.setattr(dnd, "_gsettings", lambda: "/usr/bin/gsettings")

    def run(*a, **k):
        raise subprocess.TimeoutExpired("gsettings", 1.5)
    monkeypatch.setattr(dnd.subprocess, "run", run)
    assert dnd.do_not_disturb() is False


class _FakeProc:
    def __init__(self, out): self.out = out
    def readAllStandardOutput(self): return self.out.encode()


def test_watcher_follows_changes(qapp):
    w = dnd.DndWatcher()                      # no gsettings in tests: starts off, no process
    assert w.on is False and w._proc is None
    seen = []
    w.changed.connect(seen.append)
    w._proc = _FakeProc("show-banners: false\n")
    w._read()
    w._proc = _FakeProc("show-banners: false\nshow-banners: true\n")
    w._read()
    assert seen == [True, False] and w.on is False


def test_tray_dot_red_in_do_not_disturb(qapp):
    from core.state import AppState, Connection
    from ui.shell.tray import ShellTray, tray_pixmap
    st = AppState()
    st.set("connection", Connection.CONNECTED)
    t = ShellTray()
    t.bind_state(st)
    red = tray_pixmap("dnd").toImage()
    t._dnd.on = True
    t._dnd.changed.emit(True)
    assert "Do Not Disturb" in t._tray.toolTip()
    assert "Do Not Disturb" in t._act_status.text()
    px = red.pixelColor(58, 58)
    assert px.red() > 200 and px.green() < 120                       # the dot is red
    t._dnd.on = False
    t._dnd.changed.emit(False)
    assert "Do Not Disturb" not in t._tray.toolTip()
