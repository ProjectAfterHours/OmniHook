"""Phone screen: the set-up checklist and opening scrcpy (no phone needed)."""
import time

import pytest

from core.services import phone_screen as ps

ADB_READY = ("List of devices attached\n"
             "ABC123  device usb:3-4.1 product:blazer model:Pixel_10_Pro device:blazer transport_id:1\n")
ADB_UNAUTH = "List of devices attached\nABC123  unauthorized usb:3-4.1 transport_id:1\n"
ADB_NONE = "* daemon started successfully\nList of devices attached\n\n"
BOTH = lambda t: f"/usr/bin/{t}"


def chk(out=ADB_NONE, which=BOTH, vendors=()):
    return ps.check(run=lambda cmd: out, which=which, vendors=lambda: set(vendors))


def test_parse_devices():
    d, = ps.parse_devices(ADB_READY)
    assert d == {"serial": "ABC123", "state": "device", "model": "Pixel 10 Pro"}
    assert ps.parse_devices(ADB_NONE) == []


def test_checklist_steps_in_order():
    st = chk(which=lambda t: None)
    assert st.state == ps.NO_TOOLS and st.missing == ["scrcpy", "adb"]
    assert st.steps == {"tools": False, "plugged": None, "debugging": None, "allowed": None}
    st = chk()                                         # tools, nothing plugged in
    assert st.steps == {"tools": True, "plugged": False, "debugging": None, "allowed": None}
    st = chk(vendors={"18d1"})                         # Pixel on USB, debugging off
    assert st.steps == {"tools": True, "plugged": True, "debugging": False, "allowed": None}
    st = chk(ADB_UNAUTH)                               # "Allow USB debugging?" not tapped
    assert st.state == ps.UNAUTHORIZED
    assert st.steps == {"tools": True, "plugged": True, "debugging": True, "allowed": False}
    st = chk(ADB_READY)
    assert st.state == ps.READY and st.model == "Pixel 10 Pro"
    assert all(st.steps.values())


def test_other_usb_devices_dont_count_as_a_phone():
    assert chk(vendors={"05ac", "046d"}).steps["plugged"] is False   # Apple display, Logitech


def test_command_has_no_audio_and_the_right_phone():
    cmd = ps.command(chk(ADB_READY))
    assert cmd[0] == "scrcpy" and "--no-audio" in cmd
    assert cmd[cmd.index("--serial") + 1] == "ABC123"
    assert cmd[cmd.index("--window-title") + 1] == "Pixel 10 Pro"


def test_adb_failure_is_explained():
    def boom(cmd):
        raise OSError("no")
    st = ps.check(run=boom, which=BOTH, vendors=set)
    assert st.state == ps.NO_PHONE and "plug it in again" in st.error


@pytest.fixture
def qapp():
    from PyQt6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def wait(qapp, cond, secs=3.0):
    end = time.time() + secs
    while time.time() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return cond()


@pytest.fixture
def page(qapp):
    from core.state import AppState
    from ui.shell.context import ShellContext
    from ui.shell.pages.phone_screen import PhoneScreenPage
    result = {"out": ADB_NONE, "which": BOTH, "vendors": ()}
    screen = ps.PhoneScreen(checker=lambda: chk(**result))
    ctx = ShellContext(state=AppState(), contacts=None, cfg=None, dial=lambda n: None,
                       command=lambda *a: None, suggestions=None, audio_devices=None,
                       intelligence=None)
    p = PhoneScreenPage(ctx, screen=screen)
    yield p, screen, result
    p._poll.stop()


def test_page_walks_through_the_steps(page, qapp):
    p, screen, result = page
    result["which"] = lambda t: None
    screen.refresh()
    assert wait(qapp, lambda: p.headline.text() == "4 steps to go")
    assert "copy" in p.buttons and not p.open_btn.isVisibleTo(p)
    result.update(which=BOTH, vendors={"18d1"})
    screen.refresh()
    assert wait(qapp, lambda: p.headline.text() == "2 steps to go")
    result["out"] = ADB_READY
    screen.refresh()
    assert wait(qapp, lambda: p.headline.text() == "Ready: Pixel 10 Pro")
    assert p.open_btn.isVisibleTo(p)


def test_open_and_close_runs_scrcpy(page, qapp, monkeypatch):
    p, screen, result = page
    result["out"] = ADB_READY
    screen.refresh()
    assert wait(qapp, lambda: screen.status.state == ps.READY)
    # Stand-in for scrcpy: a process that runs until it's closed.
    monkeypatch.setattr(ps, "command", lambda st: ["sleep", "30"])
    p.open_btn.click()
    assert wait(qapp, lambda: screen.is_open)
    assert p.headline.text().startswith("Showing Pixel 10 Pro") and p.close_btn.isVisibleTo(p)
    p.close_btn.click()
    assert wait(qapp, lambda: not screen.is_open and screen.status.state == ps.READY)
    assert screen.status.error == ""


def test_scrcpy_failure_is_shown(page, qapp, monkeypatch):
    p, screen, result = page
    result["out"] = ADB_READY
    screen.refresh()
    assert wait(qapp, lambda: screen.status.state == ps.READY)
    monkeypatch.setattr(ps, "command",
                        lambda st: ["sh", "-c", "echo 'ERROR: Could not find any ADB device'; exit 1"])
    screen.open()
    assert wait(qapp, lambda: "Could not find any ADB device" in p.subline.text())


def test_sidebar_has_phone_screen(qapp):
    from core.state import AppState
    from ui.shell.sidebar import Sidebar
    s = Sidebar(AppState())
    assert s.buttons["phone_screen"].full_text == "Phone screen"
