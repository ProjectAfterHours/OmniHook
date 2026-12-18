"""core/services and core/state — presentation helpers without widgets."""
import base64
from datetime import date, datetime, timezone

import pytest

from contacts.models import CallLog, Contact
from core.services import audio_devices as ad, history, people
from core.state import AppState, CallInfo, CallPhase, Connection


# ── audio devices ────────────────────────────────────────────────────────────

SINKS = [{"name": "alsa_output.usb-Apple_Inc._Studio_Display", "description": "Studio Display Speakers"},
         {"name": "handsfree_ec_sink", "description": "EC"}]
SOURCES = [{"name": "alsa_input.usb-Apple_Inc._Studio_Display", "description": "Studio Display Mic"},
           {"name": "alsa_output.usb-Apple.monitor", "description": "Monitor of X"},
           {"name": "handsfree_ec_source", "description": "EC"}]


def test_outputs_include_default_and_hide_internal():
    devs = ad.parse_devices(SINKS, sources=False)
    assert [d.name for d in devs] == ["", "alsa_output.usb-Apple_Inc._Studio_Display"]
    assert devs[0].description == "System default"


def test_inputs_hide_monitors():
    devs = ad.parse_devices(SOURCES, sources=True)
    assert [d.description for d in devs] == ["System default", "Studio Display Mic"]


def test_list_outputs_uses_runner_and_survives_failure():
    import json
    assert len(ad.list_outputs(runner=lambda *a, **k: json.dumps(SINKS))) == 2

    def boom(*a, **k):
        raise FileNotFoundError("pactl")
    assert [d.name for d in ad.list_outputs(runner=boom)] == [""]


def test_tone_and_rms():
    pcm = ad.tone_pcm(ms=100)
    assert len(pcm) == 16000 * 2 // 10
    assert ad.rms_level(pcm) > 0.1
    assert ad.rms_level(b"\x00\x00" * 100) == 0.0
    assert ad.rms_level(b"") == 0.0


# ── history ──────────────────────────────────────────────────────────────────

def test_group_labels():
    today = date(2026, 12, 18)
    assert history.group_label(today, today) == "Today"
    assert history.group_label(date(2026, 12, 17), today) == "Yesterday"
    assert history.group_label(date(2026, 12, 15), today) == "Tuesday"
    assert history.group_label(date(2026, 11, 2), today) == "November 2"
    assert history.group_label(date(2025, 11, 2), today) == "November 2, 2025"


@pytest.mark.parametrize("sec,label", [(0, ""), (5, "0:05"), (65, "1:05"), (3725, "1:02:05")])
def test_duration_label(sec, label):
    assert history.duration_label(sec) == label


def test_format_timer():
    assert history.format_timer(0) == "00:00"
    assert history.format_timer(222) == "03:42"
    assert history.format_timer(3600) == "1:00:00"


def test_build_recents_resolves_names_and_local_time():
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    alice = Contact(id=1, display_name="Alice", phone_number="+13305550101")
    entries = [CallLog(id=1, direction="missed", number="+13305550101", started_at=now),
               CallLog(id=2, direction="outgoing", number="+442079460958", started_at=now, duration_sec=61),
               CallLog(id=3, direction="incoming", number="", started_at="garbage")]
    items = history.build_recents(
        entries, resolve=lambda e: alice if e.number == "+13305550101" else None,
        fmt_number=lambda n: f"fmt({n})")
    assert items[0].name == "Alice" and items[0].group == "Today"
    assert items[1].name == "fmt(+442079460958)" and items[1].duration_label == "1:01"
    assert items[2].name == "Unknown" and items[2].group == "Earlier"


# ── people ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name,expected", [
    ("Alice Anders", "AA"), ("alice", "A"), ("Mary Jo Smith", "MS"), ("", "#"),
    ("+1 330 555 0101", "#"), ("  Bob  ", "B"),
])
def test_initials(name, expected):
    assert people.initials(name) == expected


def test_avatar_color_stable():
    assert people.avatar_color("Alice") == people.avatar_color("Alice")
    assert people.avatar_color("Alice") in people.AVATAR_COLORS


def test_vcard_photo():
    data = b"\x89PNGfake"
    vc = "BEGIN:VCARD\r\nFN:A\r\nPHOTO;ENCODING=b;TYPE=PNG:" + base64.b64encode(data).decode()[:4] \
         + "\r\n " + base64.b64encode(data).decode()[4:] + "\r\nEND:VCARD"
    assert people.vcard_photo(vc) == data
    assert people.vcard_photo("BEGIN:VCARD\nPHOTO;VALUE=uri:https://x/y.jpg\nEND:VCARD") is None
    assert people.vcard_photo(None) is None


def test_photo_prefers_user_upload():
    c = Contact(photo_data=b"user", raw_vcard="PHOTO:" + base64.b64encode(b"vc").decode())
    assert people.photo_for(c) == b"user"
    assert people.photo_for(Contact(raw_vcard="PHOTO:" + base64.b64encode(b"vc").decode())) == b"vc"


def test_sorting_puts_letters_before_numbers():
    cs = [Contact(display_name="+1 555"), Contact(display_name="bob"), Contact(display_name="Alice")]
    assert [c.display_name for c in sorted(cs, key=people.sort_key)] == ["Alice", "bob", "+1 555"]
    assert people.section_letter(cs[0]) == "#"


# ── state ────────────────────────────────────────────────────────────────────

def test_state_emits_only_on_change(qtbot=None):
    s = AppState()
    seen = []
    s.changed.connect(seen.append)
    s.set("connection", Connection.CONNECTED)
    s.set("connection", Connection.CONNECTED)
    s.update("phone", battery=3)
    s.update("phone", battery=3)
    assert seen == ["connection", "phone"]
    assert s.connected and s.phone.battery_percent == 60


def test_state_rejects_unknown_field():
    with pytest.raises(AttributeError):
        AppState().set("nope", 1)


def test_call_duration():
    c = CallInfo(phase=CallPhase.ACTIVE, started_at=100.0)
    assert c.duration(now=165.5) == 65
    assert CallInfo().duration() == 0


# ── contact service ──────────────────────────────────────────────────────────

from contacts.store import ContactStore
from core.services.contacts import ContactService, matches


@pytest.fixture
def svc(tmp_path):
    store = ContactStore(tmp_path / "c.db")
    state = AppState()
    events = []
    state.contacts_changed.connect(lambda: events.append(1))
    yield ContactService(store, state), events
    store.close()


def test_add_rename_favorite_delete(svc):
    s, events = svc
    cid = s.add("Alice Anders", "(330) 555-0101")
    s.add("Alice Anders", "(330) 555-0101")         # same details: still a separate manual entry
    assert len(s.all()) == 2
    s.rename(cid, "Ally")
    assert s.get(cid).effective_name == "Ally"
    s.rename(cid, "  ")
    assert s.get(cid).effective_name == "Alice Anders"
    assert s.toggle_favorite(cid) is True
    assert [c.id for c in s.favorites()] == [cid]
    s.delete(cid)
    assert s.get(cid) is None
    assert len(events) == 6


@pytest.mark.parametrize("q,hit", [
    ("ali", True), ("ANDERS", True), ("5550101", True), ("330-555-0101", True),
    ("+1 330 555 0101", True), ("bob", False), ("9999", False), ("", True),
])
def test_matches(q, hit):
    c = Contact(display_name="Alice Anders", phone_number="+13305550101")
    assert matches(c, q, "US") is hit


# ── desktop integration ──────────────────────────────────────────────────────

from core.services import desktop


@pytest.fixture
def xdg(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    return tmp_path


def test_desktop_entry_fields():
    text = desktop.desktop_entry()
    assert "StartupWMClass=handsfree" in text and "Icon=handsfree" in text
    assert "Categories=Network;Telephony;" in text
    assert "main.py" in text and "--minimised" not in text
    assert "--minimised" in desktop.desktop_entry(autostart=True)


def test_autostart_toggle(xdg):
    assert not desktop.autostart_enabled()
    desktop.set_autostart(True)
    assert desktop.autostart_enabled()
    assert desktop.autostart_path().parent == xdg / "config" / "autostart"
    desktop.set_autostart(False)
    assert not desktop.autostart_enabled()
    desktop.set_autostart(False)          # idempotent


def test_install_launcher(xdg):
    p = desktop.install_launcher()
    assert p == xdg / "data" / "applications" / "handsfree.desktop"
    assert (xdg / "data" / "icons" / "hicolor" / "256x256" / "apps" / "handsfree.png").exists()
