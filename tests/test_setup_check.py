"""Set-up check: the checks, the WirePlumber fix, the controller and the page."""
import subprocess
import time
from types import SimpleNamespace

import pytest
from PyQt6.QtWidgets import QApplication

from core.services import setup_check as sc
from core.state import AppState, Connection

PHONE = {"path": "/org/bluez/hci0/dev_0A_1B_2C_3D_4E_5F", "name": "Pixel", "connected": False}
ON = [{"path": "/org/bluez/hci0", "powered": True}]


def keys(checks, status=sc.PROBLEM):
    return [c.key for c in checks if c.status == status]


# ── evaluate ─────────────────────────────────────────────────────────────────

def test_all_good():
    r = sc.SetupReport(sc.evaluate(sc.Facts(adapters=ON, phones=[PHONE], registration=sc.REG_OK)),
                       checked=True)
    assert r.ready and not r.problems
    assert [c.key for c in r.checks] == ["power", "calls_role", "phone"]


def test_no_bluetooth_service_stops_there():
    checks = sc.evaluate(sc.Facts(bluez=False))
    assert keys(checks) == ["bluetooth_service"] and len(checks) == 1
    assert "systemctl enable --now bluetooth" in checks[0].detail


def test_no_adapter():
    assert keys(sc.evaluate(sc.Facts(adapters=[]))) == ["adapter"]


def test_bluetooth_off_offers_turn_on():
    c = sc.evaluate(sc.Facts(adapters=[{"powered": False}], phones=[PHONE],
                             registration=sc.REG_OK))
    power = next(x for x in c if x.key == "power")
    assert power.status == sc.PROBLEM and power.action == "power_on"


def test_wireplumber_conflict_offers_fix():
    c = sc.evaluate(sc.Facts(adapters=ON, phones=[PHONE], registration=sc.REG_CONFLICT,
                             roles_claim_hf=None))
    role = next(x for x in c if x.key == "calls_role")
    assert role.status == sc.PROBLEM and role.action == "fix_calls" and role.action_label == "Fix it"
    assert "WirePlumber" in role.detail and "No password" in role.detail


def test_conflict_after_fix_with_role_released_blames_another_program():
    c = sc.evaluate(sc.Facts(adapters=ON, phones=[PHONE], registration=sc.REG_CONFLICT,
                             roles_claim_hf=False, fix_tried=True))
    role = next(x for x in c if x.key == "calls_role")
    assert role.title == "Another program has the phone-call role" and role.action == "recheck"


def test_no_phone_offers_bluetooth_settings():
    c = sc.evaluate(sc.Facts(adapters=ON, phones=[], registration=sc.REG_OK))
    phone = next(x for x in c if x.key == "phone")
    assert phone.status == sc.PROBLEM and phone.action == "open_bluetooth"


def test_pending_registration_is_not_a_problem():
    c = sc.evaluate(sc.Facts(adapters=ON, phones=[PHONE]))
    assert keys(c) == [] and keys(c, sc.INFO) == ["calls_role"]


# ── WirePlumber configuration ────────────────────────────────────────────────

@pytest.fixture
def wp_dirs(tmp_path, monkeypatch):
    sys_d = tmp_path / "usr"
    user_d = tmp_path / "home/.config/wireplumber/wireplumber.conf.d"
    sys_d.mkdir(parents=True)
    user_d.mkdir(parents=True)
    monkeypatch.setattr(sc, "_conf_dirs", lambda home: [sys_d, user_d])
    return tmp_path / "home", sys_d, user_d


def test_roles_default_when_no_setting(wp_dirs):
    home, _, _ = wp_dirs
    assert sc.roles_claim_hf(home) is None


def test_roles_setting_read_in_name_order(wp_dirs):
    home, sys_d, user_d = wp_dirs
    (sys_d / "50-a.conf").write_text("monitor.bluez.properties = {\n"
                                     "  bluez5.roles = [ a2dp_sink hfp_hf hfp_ag ]\n}\n")
    assert sc.roles_claim_hf(home) is True
    (user_d / "99-handsfree.conf").write_text(
        "# bluez5.roles = [ hfp_hf ]  (a comment)\n"
        "monitor.bluez.properties = {\n  bluez5.roles = [ a2dp_sink hsp_hs hfp_ag ]\n}\n")
    assert sc.roles_claim_hf(home) is False


def test_fix_writes_setting_and_restarts_wireplumber(wp_dirs):
    home, _, _ = wp_dirs
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        out = "wireplumber\nCompiled with libwireplumber 0.5.13\n" if cmd[0] == "wireplumber" else ""
        return SimpleNamespace(returncode=0, stdout=out, stderr="")
    ok, msg = sc.apply_calls_fix(home, run=run)
    assert ok and "phone-call role" in msg
    f = home / ".config/wireplumber/wireplumber.conf.d/99-omnihook.conf"
    assert f.read_text() == sc.FIX_TEXT
    assert ["systemctl", "--user", "restart", "wireplumber"] in calls
    assert sc.roles_claim_hf(home) is False          # the fix reads back as released
    assert "hfp_hf" not in sc.ROLES_WITHOUT_HF and "hfp_ag" in sc.ROLES_WITHOUT_HF


def test_fix_for_wireplumber_0_4_writes_lua(tmp_path):
    run = lambda cmd, **kw: SimpleNamespace(
        returncode=0, stdout="Compiled with libwireplumber 0.4.17", stderr="")
    ok, _ = sc.apply_calls_fix(tmp_path, run=run)
    f = tmp_path / ".config/wireplumber/bluetooth.lua.d/51-omnihook.lua"
    assert ok and 'bluez_monitor.properties["bluez5.roles"]' in f.read_text()


def test_fix_reports_a_failed_restart(tmp_path):
    def run(cmd, **kw):
        if cmd[0] == "systemctl":
            return SimpleNamespace(returncode=1, stdout="", stderr="Unit not found.")
        return SimpleNamespace(returncode=0, stdout="libwireplumber 0.5.1", stderr="")
    ok, msg = sc.apply_calls_fix(tmp_path, run=run)
    assert not ok and "Unit not found." in msg and "Log out" in msg


# ── Controller ───────────────────────────────────────────────────────────────

@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


class FakeHfp:
    def __init__(self, facts):
        self.facts = facts
        self.reregistered = 0
        self.ctl = None
        self.succeed_on_retry = True

    def bluez_facts(self):
        return dict(self.facts)

    def reregister(self):
        self.reregistered += 1
        if self.succeed_on_retry:
            self.ctl.on_registration(sc.REG_OK, "")


def wait(qapp, cond, ms=3000):
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def make_ctl(qapp, monkeypatch, facts, fixer=None):
    from core import setup_controller as scm
    monkeypatch.setattr(scm, "RETRY_AFTER_FIX_MS", (10, 20, 30))
    st = AppState()
    hfp = FakeHfp(facts)
    ready, opened, power = [], [], []
    ctl = scm.SetupController(st, hfp=lambda: hfp, power_on=lambda: power.append(1),
                              on_ready=lambda: ready.append(1),
                              open_bluetooth=lambda: opened.append(1),
                              fixer=fixer or (lambda: (True, "Fixed.")),
                              roles=lambda: None, studio=lambda: (False, False),
                              studio_fixer=lambda: (True, "Applied."))
    hfp.ctl = ctl
    return st, ctl, hfp, ready, opened, power


def test_controller_fixes_the_conflict_and_reconnects(qapp, monkeypatch):
    st, ctl, hfp, ready, _, _ = make_ctl(qapp, monkeypatch,
                                         {"bluez": True, "adapters": ON, "phones": [PHONE]})
    ctl.on_registration(sc.REG_CONFLICT, "org.bluez.Error.AlreadyExists")
    assert wait(qapp, lambda: st.setup.checked)
    assert [c.action for c in st.setup.problems] == ["fix_calls"]
    ctl.action("fix_calls")
    assert wait(qapp, lambda: st.setup.ready and not st.setup.busy)
    assert hfp.reregistered >= 1 and ready == [1] and st.setup.message == "Fixed."


def test_controller_fix_that_cannot_take_the_role(qapp, monkeypatch):
    st, ctl, hfp, ready, _, _ = make_ctl(qapp, monkeypatch,
                                         {"bluez": True, "adapters": ON, "phones": [PHONE]})
    hfp.succeed_on_retry = False
    ctl._roles = lambda: False
    ctl.on_registration(sc.REG_CONFLICT, "")
    assert wait(qapp, lambda: st.setup.checked)
    ctl.action("fix_calls")
    assert wait(qapp, lambda: hfp.reregistered == 3 and not st.setup.busy, 4000)
    assert wait(qapp, lambda: any(c.title == "Another program has the phone-call role"
                                  for c in st.setup.checks))
    assert ready == []


def test_controller_failed_fix_shows_why(qapp, monkeypatch):
    st, ctl, *_ = make_ctl(qapp, monkeypatch, {"bluez": True, "adapters": ON, "phones": [PHONE]},
                           fixer=lambda: (False, "Couldn't restart WirePlumber."))
    ctl.on_registration(sc.REG_CONFLICT, "")
    ctl.action("fix_calls")
    assert wait(qapp, lambda: st.setup.message == "Couldn't restart WirePlumber."
                and not st.setup.busy)


def test_controller_other_actions(qapp, monkeypatch):
    st, ctl, _, _, opened, power = make_ctl(qapp, monkeypatch,
                                            {"bluez": True, "adapters": ON, "phones": []})
    ctl.action("open_bluetooth")
    ctl.action("power_on")
    assert opened == [1] and power == [1]


def test_controller_rechecks_when_devices_change(qapp, monkeypatch):
    facts = {"bluez": True, "adapters": ON, "phones": []}
    st, ctl, hfp, *_ = make_ctl(qapp, monkeypatch, facts)
    ctl.on_registration(sc.REG_OK, "")
    assert wait(qapp, lambda: [c.key for c in st.setup.problems] == ["phone"])
    hfp.facts = {**facts, "phones": [PHONE]}
    st.set("devices", [PHONE])
    assert wait(qapp, lambda: st.setup.ready)


# ── Interface ────────────────────────────────────────────────────────────────

def test_setup_page_shows_fix_button_and_sends_action(qapp):
    from ui.shell.context import ShellContext
    from ui.shell.pages.setup import SetupPage
    st = AppState()
    sent = []
    ctx = ShellContext(state=st, contacts=None, cfg=None, dial=lambda n: None,
                       command=lambda *a: sent.append(a), suggestions=None, audio_devices=None,
                       intelligence=None)
    page = SetupPage(ctx)
    assert page.headline.text() == "Checking this computer…"
    st.set("setup", sc.SetupReport(sc.evaluate(sc.Facts(adapters=ON, phones=[PHONE],
                                                        registration=sc.REG_CONFLICT)), True))
    assert "one thing" in page.headline.text()
    page.buttons["fix_calls"].click()
    assert sent == [("setup_action", "fix_calls")]
    st.set("setup", sc.SetupReport(st.setup.checks, True, busy="Fixing: restarting audio…"))
    assert page.headline.text() == "Fixing: restarting audio…"
    assert not page.buttons["fix_calls"].isEnabled()
    st.set("setup", sc.SetupReport(sc.evaluate(sc.Facts(adapters=ON, phones=[PHONE],
                                                        registration=sc.REG_OK)), True,
                                   message="Fixed: OmniHook now has the phone-call role."))
    assert page.headline.text() == "Everything's ready" and page.buttons == {}


def test_sidebar_says_set_up_needed(qapp):
    from PyQt6.QtWidgets import QLabel, QPushButton
    from ui.shell.sidebar import Sidebar
    st = AppState()
    bar = Sidebar(st)
    st.set("setup", sc.SetupReport(sc.evaluate(sc.Facts(adapters=ON, phones=[],
                                                        registration=sc.REG_CONFLICT)), True))
    assert "Set-up needed" in [w.text() for w in bar.findChildren(QLabel)]
    assert "Fix set-up" in [b.text() for b in bar.findChildren(QPushButton)]
    st.set("connection", Connection.BT_OFF)
    assert "Bluetooth is off" in [w.text() for w in bar.findChildren(QLabel)]


# ── Bluetooth: registration outcome is reported, not just logged ─────────────

class _DbusError(Exception):
    def __init__(self, name):
        super().__init__(name)
        self._dbus_error_name = name


def _fake_dbus(monkeypatch, error=None):
    import sys
    import types
    calls = []

    class PM:
        def RegisterProfile(self, *a):
            calls.append(a)
            if error:
                raise _DbusError(error)
    mod = types.SimpleNamespace(Interface=lambda obj, name: PM(), ObjectPath=str, String=str,
                                UInt16=int, Boolean=bool, service=types.SimpleNamespace())
    monkeypatch.setitem(sys.modules, "dbus", mod)
    monkeypatch.setitem(sys.modules, "dbus.service", mod.service)
    return calls


@pytest.mark.parametrize("error,status", [
    (None, sc.REG_OK),
    ("org.bluez.Error.AlreadyExists", sc.REG_CONFLICT),
    ("org.bluez.Error.NotPermitted", sc.REG_CONFLICT),
    ("org.bluez.Error.Failed", sc.REG_ERROR),
])
def test_profile_registration_outcome_is_reported(monkeypatch, error, status):
    import bluetooth.hfp_profile as hp
    _fake_dbus(monkeypatch, error)
    monkeypatch.setattr(hp, "_HfpProfileObject", lambda *a, **k: object())
    got = []
    m = hp.HfpProfileManager(on_registration=lambda s, d: got.append(s))
    m._bus = SimpleNamespace(get_object=lambda *a: None)
    m._register_profile()
    assert got == [status] and m.registration == status


def test_stop_wireplumber_fallback_is_gone():
    import bluetooth.hfp_profile as hp
    assert not hasattr(hp.HfpProfileManager, "_stop_wireplumber_and_retry")


# ── Studio Display recommendation ────────────────────────────────────────────

def test_studio_display_is_a_recommendation_not_a_problem():
    f = sc.Facts(adapters=ON, phones=[PHONE], registration=sc.REG_OK, studio_display=True)
    r = sc.SetupReport(sc.evaluate(f), checked=True)
    studio = next(c for c in r.checks if c.key == "studio_display")
    assert studio.status == sc.SUGGEST and studio.action == "fix_studio_display"
    assert r.ready                              # never blocks calls
    f.studio_fixed = True
    assert next(c for c in sc.evaluate(f) if c.key == "studio_display").status == sc.OK
    f.studio_display = False
    assert not any(c.key == "studio_display" for c in sc.evaluate(f))


def test_studio_display_detection(wp_dirs):
    home, _, user_d = wp_dirs
    run = lambda cmd, **kw: SimpleNamespace(
        returncode=0, stdout="61\talsa_output.usb-Apple_Inc._Studio_Display_X-00.analog-stereo\n",
        stderr="")
    assert sc.studio_display_present(run)
    assert not sc.studio_display_present(lambda *a, **k: SimpleNamespace(stdout="1\talsa_output.pci\n"))
    assert not sc.studio_fix_present(home)
    (user_d / "98-studio-display-clock.conf").write_text(sc.STUDIO_TEXT.replace(
        "# Written by OmniHook", "# hand-written"))
    assert sc.studio_fix_present(home)            # an existing hand-made rule counts


def test_studio_fix_writes_rule_and_restarts(wp_dirs):
    home, _, _ = wp_dirs
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout="libwireplumber 0.5.13", stderr="")
    ok, msg = sc.apply_studio_fix(home, run=run)
    f = home / ".config/wireplumber/wireplumber.conf.d/98-omnihook-studio-display.conf"
    assert ok and f.read_text() == sc.STUDIO_TEXT and "priority.driver = 2500" in sc.STUDIO_TEXT
    assert ["systemctl", "--user", "restart", "wireplumber"] in calls
    assert sc.studio_fix_present(home)


def test_audio_fixes_refused_during_a_call(qapp, monkeypatch):
    from core.state import CallInfo, CallPhase
    st, ctl, *_ = make_ctl(qapp, monkeypatch, {"bluez": True, "adapters": ON, "phones": [PHONE]})
    fixed = []
    ctl._studio_fixer = lambda: fixed.append(1) or (True, "")
    st.set("call", CallInfo(phase=CallPhase.ACTIVE))
    ctl.action("fix_studio_display")
    ctl.action("fix_calls")
    assert fixed == [] and "Not during a call" in st.setup.message and not st.setup.busy


def test_studio_apply_from_controller(qapp, monkeypatch):
    st, ctl, *_ = make_ctl(qapp, monkeypatch, {"bluez": True, "adapters": ON, "phones": [PHONE]})
    ctl.action("fix_studio_display")
    assert wait(qapp, lambda: st.setup.message == "Applied." and not st.setup.busy)


# ── Voice dialing download ───────────────────────────────────────────────────

def _voice(f_voice, **kw):
    f = sc.Facts(adapters=ON, phones=[PHONE], registration=sc.REG_OK, voice=f_voice, **kw)
    r = sc.SetupReport(sc.evaluate(f), checked=True)
    return r, [c for c in r.checks if c.key == "voice"]


def test_voice_check_states():
    r, (c,) = _voice("missing", voice_mb=40)
    assert c.status == sc.SUGGEST and c.action == "install_voice" and "40 MB" in c.title
    assert r.ready                                   # a recommendation, not a blocker
    _, (c,) = _voice("installing", voice_progress=(12_000_000, 40_000_000))
    assert c.status == sc.INFO and "12 of 40 MB" in c.title and c.action == "cancel_voice"
    _, (c,) = _voice("ready")
    assert c.status == sc.OK
    _, (c,) = _voice("no_engine")
    assert c.status == sc.INFO and "--no-voice" in c.detail
    _, none = _voice(None)
    assert none == []


from PyQt6.QtCore import QObject, pyqtSignal


class FakeEngine(QObject):
    status_changed = pyqtSignal()
    install_progress = pyqtSignal(int, int)
    install_finished = pyqtSignal(bool, str)

    def __init__(self):
        super().__init__()
        self.spec = SimpleNamespace(approx_mb=40)
        self.cfg = SimpleNamespace(intelligence=SimpleNamespace(voice_dial=True))
        self.installing = False
        self.model = False
        self.cancelled = False

    def status(self):
        return SimpleNamespace(ready=self.model, engine="0.3.45")

    def install(self):
        self.installing = True
        self.status_changed.emit()

    def cancel_install(self):
        self.cancelled = True

    def finish(self, ok=True):
        self.installing = False
        self.model = ok
        self.install_finished.emit(ok, "" if ok else "Couldn't download the speech model.")
        self.status_changed.emit()


def test_controller_downloads_voice_model_with_progress(qapp, monkeypatch):
    st, ctl, *_ = make_ctl(qapp, monkeypatch, {"bluez": True, "adapters": ON, "phones": [PHONE]})
    eng = FakeEngine()
    ctl._voice = lambda: eng
    ctl.on_registration(sc.REG_OK, "")
    voice = lambda: next((c for c in st.setup.checks if c.key == "voice"), None)
    assert wait(qapp, lambda: voice() is not None and voice().action == "install_voice")
    ctl.action("install_voice")
    assert eng.installing and voice().status == sc.INFO
    eng.install_progress.emit(20_000_000, 40_000_000)
    assert "20 of 40 MB" in voice().title
    ctl.action("cancel_voice")
    assert eng.cancelled
    eng.finish(ok=True)
    assert voice().status == sc.OK and "Voice dialing is ready" in st.setup.message


def test_setup_page_download_button(qapp):
    from ui.shell.context import ShellContext
    from ui.shell.pages.setup import SetupPage
    st = AppState()
    sent = []
    ctx = ShellContext(state=st, contacts=None, cfg=None, dial=lambda n: None,
                       command=lambda *a: sent.append(a), suggestions=None, audio_devices=None,
                       intelligence=None)
    page = SetupPage(ctx)
    r, _ = _voice("missing")
    st.set("setup", r)
    page.buttons["install_voice"].click()
    r, _ = _voice("installing", voice_progress=(1_000_000, 40_000_000))
    st.set("setup", r)
    assert page.buttons["cancel_voice"].isEnabled()
    page.buttons["cancel_voice"].click()
    assert sent == [("setup_action", "install_voice"), ("setup_action", "cancel_voice")]
