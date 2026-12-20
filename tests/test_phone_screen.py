"""Phone screen: the set-up checklist and opening scrcpy (no phone needed)."""
import time

import pytest

from core.services import phone_screen as ps

ADB_READY = ("List of devices attached\n"
             "ABC123  device usb:3-4.1 product:blazer model:Pixel_10_Pro device:blazer transport_id:1\n")
ADB_UNAUTH = "List of devices attached\nABC123  unauthorized usb:3-4.1 transport_id:1\n"
ADB_NONE = "* daemon started successfully\nList of devices attached\n\n"
BOTH = lambda t: f"/usr/bin/{t}"


def chk(out=ADB_NONE, which=BOTH, vendors=(), connect=""):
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


class FakeStore(dict):
    def value(self, k, default=None, type=None):
        return self.get(k, default)

    def setValue(self, k, v):
        self[k] = v

    def remove(self, k):
        self.pop(k, None)


@pytest.fixture
def page(qapp):
    from core.state import AppState
    from ui.shell.context import ShellContext
    from ui.shell.pages.phone_screen import PhoneScreenPage
    result = {"out": ADB_NONE, "which": BOTH, "vendors": ()}
    screen = ps.PhoneScreen(checker=lambda connect="": chk(**result), store=FakeStore())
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


# ── Wi-Fi ───────────────────────────────────────────────────────────────────

ADB_BOTH = ADB_READY + "192.168.1.50:5555  device product:blazer model:Pixel_10_Pro device:blazer transport_id:2\n"
ADB_WIFI = "List of devices attached\n192.168.1.50:5555  device product:blazer model:Pixel_10_Pro device:blazer transport_id:2\n"
ADB_WIFI_STALE = "List of devices attached\n192.168.1.50:5555  offline product:blazer model:Pixel_10_Pro transport_id:2\n"


def test_check_prefers_usb_then_wifi_and_ignores_stale_wifi():
    st = chk(ADB_BOTH, vendors={"18d1"})
    assert st.state == ps.READY and not st.wifi and st.serial == "ABC123"
    st = chk(ADB_WIFI)
    assert st.state == ps.READY and st.wifi and st.serial == "192.168.1.50:5555"
    assert all(st.steps.values())
    assert chk(ADB_WIFI_STALE).state == ps.NO_PHONE


def test_check_reconnects_to_the_remembered_address():
    calls = []

    def run(cmd):
        calls.append(cmd)
        return ADB_WIFI if ["adb", "connect", "192.168.1.50:5555"] in calls else ADB_NONE
    st = ps.check(run=run, which=BOTH, vendors=set, connect="192.168.1.50:5555")
    assert st.state == ps.READY and st.wifi
    assert ["adb", "connect", "192.168.1.50:5555"] in calls


IP_OUT = ("31: wlan0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500\n"
          "    inet 192.168.1.50/24 brd 192.168.1.255 scope global wlan0\n")


def test_switch_to_wifi_commands():
    calls = []

    def run(cmd):
        calls.append(cmd)
        if cmd[-2:] == ["show", "wlan0"]:
            return IP_OUT
        if cmd[:2] == ["adb", "devices"]:
            return ADB_BOTH
        return ""
    assert ps.switch_to_wifi("ABC123", run=run, sleep=lambda s: None) == "192.168.1.50:5555"
    assert ["adb", "-s", "ABC123", "tcpip", "5555"] in calls
    assert ["adb", "connect", "192.168.1.50:5555"] in calls


def test_switch_needs_the_phone_on_wifi():
    with pytest.raises(ps.SwitchError, match="isn't on Wi-Fi"):
        ps.switch_to_wifi("ABC123", run=lambda cmd: "", sleep=lambda s: None)


def test_back_to_usb_commands():
    calls = []
    ps.back_to_usb("192.168.1.50:5555", run=lambda cmd: calls.append(cmd) or "")
    assert calls == [["adb", "-s", "192.168.1.50:5555", "usb"],
                     ["adb", "disconnect", "192.168.1.50:5555"]]


def test_wifi_round_trip_turns_off_when_plugged_back_in(qapp):
    """Switch while plugged in, unplug (Wi-Fi), plug back in: Wi-Fi goes off."""
    from core.state import AppState
    from ui.shell.context import ShellContext
    from ui.shell.pages.phone_screen import PhoneScreenPage
    store = FakeStore()
    now = {"out": ADB_READY, "vendors": {"18d1"}}
    unswitched = []
    screen = ps.PhoneScreen(checker=lambda connect="": chk(now["out"], vendors=now["vendors"]),
                            store=store, switcher=lambda serial: "192.168.1.50:5555",
                            unswitcher=lambda addr: unswitched.append(addr))
    ctx = ShellContext(state=AppState(), contacts=None, cfg=None, dial=lambda n: None,
                       command=lambda *a: None, suggestions=None, audio_devices=None,
                       intelligence=None)
    p = PhoneScreenPage(ctx, screen=screen)
    p._poll.stop()
    screen.refresh()
    assert wait(qapp, lambda: screen.status.state == ps.READY)
    assert p.wifi_btn.isVisibleTo(p) and not p.usb_btn.isVisibleTo(p)
    assert p.link == "usb" and p.link_icon.isVisibleTo(p)

    p.wifi_btn.click()                                   # still plugged in
    now.update(out=ADB_WIFI, vendors=set())              # the phone drops off USB while switching
    assert wait(qapp, lambda: store.get("phone_screen/wifi") == "192.168.1.50:5555"
                and not screen._busy)
    for _ in range(2):
        screen.refresh()
        assert wait(qapp, lambda: not screen._busy)
    now.update(out=ADB_BOTH, vendors={"18d1"})           # ...and comes back: not a re-plug
    screen.refresh()
    assert wait(qapp, lambda: not screen._busy)
    assert unswitched == []
    screen._switched_at = 0.0                            # long after the switch
    assert wait(qapp, lambda: store.get("phone_screen/wifi") == "192.168.1.50:5555"
                and "unplug the cable" in p.subline.text())
    assert not p.wifi_btn.isVisibleTo(p) and p.usb_btn.isVisibleTo(p)
    screen.refresh()                                     # still plugged in: stays on Wi-Fi
    assert wait(qapp, lambda: not screen._busy)
    assert unswitched == [] and store.get("phone_screen/wifi")

    now.update(out=ADB_WIFI, vendors=set())              # cable out (seen twice)
    screen.refresh()
    assert wait(qapp, lambda: not screen._busy)
    screen.refresh()
    assert wait(qapp, lambda: p.headline.text() == "Ready: Pixel 10 Pro over Wi-Fi")
    assert p.link == "wifi" and p.link_icon.isVisibleTo(p)

    now.update(out=ADB_BOTH, vendors={"18d1"})           # cable back in
    screen.refresh()
    assert wait(qapp, lambda: unswitched == ["192.168.1.50:5555"])
    assert "phone_screen/wifi" not in store
    now["out"] = ADB_READY
    assert wait(qapp, lambda: "Wi-Fi debugging is off" in p.subline.text())
    assert p.wifi_btn.isVisibleTo(p) and not p.usb_btn.isVisibleTo(p)


def test_lost_wifi_is_explained(page, qapp):
    p, screen, result = page
    screen._store.setValue("phone_screen/wifi", "192.168.1.50:5555")
    screen._store.setValue("phone_screen/unplugged", True)
    result["out"] = ADB_WIFI_STALE
    screen.refresh()
    assert wait(qapp, lambda: "connection was lost" in p.subline.text())
    assert p.usb_btn.isVisibleTo(p)
