"""Contact suggestions, device names, and the intelligence registry."""
import time

import pytest

from contacts.models import CallLog, Contact
from core.services import audio_devices as ad
from core.services.suggest import SuggestionIndex, organization, phone_entries

VCARD = """BEGIN:VCARD
VERSION:3.0
N:Smith;John;;;
FN:John Smith
ORG:Cisco Systems;Support
TEL;TYPE=CELL:+1 330-555-0123
TEL;TYPE=WORK,VOICE:(330) 555-0142
item1.TEL:216-555-0185
END:VCARD"""


def C(i, name, number, fav=False, vcard=None):
    return Contact(id=i, phone_uid=f"u{i}", display_name=name, phone_number=number,
                   is_favorite=fav, raw_vcard=vcard)


CONTACTS = [
    C(1, "John Smith", "+13305550123", vcard=VCARD),
    C(2, "Johanna Miller", "+12165550001"),
    C(3, "Mom", "+13305559999", fav=True),
    C(4, "Elena Petrova", "+359888123456"),
    C(5, "Bob Johnson", "+14405550777"),
]


def now_iso(days_ago=0):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - days_ago * 86400))


CALLS = [CallLog(direction="outgoing", number="+12165550001", started_at=now_iso(0)) for _ in range(4)]


@pytest.fixture
def idx():
    return SuggestionIndex(lambda: CONTACTS, lambda: CALLS, "US")


def names(results):
    return [s.name for s in results]


def test_phone_entries_with_types():
    es = phone_entries(CONTACTS[0], "US")
    assert [(e.e164, e.label) for e in es] == [
        ("+13305550123", "Mobile"), ("+13305550142", "Work"), ("+12165550185", "")]
    assert organization(CONTACTS[0]) == "Cisco Systems Support"


def test_first_name_last_name_and_prefix(idx):
    assert names(idx.suggest("john")) == ["John Smith", "Bob Johnson"]   # first name before last
    assert names(idx.suggest("smith")) == ["John Smith"]
    assert names(idx.suggest("jo sm")) == ["John Smith"]


def test_organization(idx):
    [s] = idx.suggest("cisco")
    assert s.name == "John Smith" and s.reason == "organization"


def test_full_number_any_format_matches_secondary_number(idx):
    [s] = idx.suggest("(330) 555-0142")
    assert s.name == "John Smith" and s.label == "Work" and s.reason == "number"


def test_partial_number(idx):
    assert "Elena Petrova" in names(idx.suggest("888123"))
    assert names(idx.suggest("55501")) == ["John Smith"]


def test_recent_calls_rank_higher(idx):
    res = idx.suggest("jo")
    assert res[0].name == "Johanna Miller"           # called 4 times today


def test_favorites_rank_and_empty_query(idx):
    top = names(idx.suggest(""))
    assert top[0] == "Mom" and "Johanna Miller" in top
    assert "Elena Petrova" not in top                 # neither favourite nor recent


def test_no_match_and_short_digits(idx):
    assert idx.suggest("zzz") == []
    assert idx.suggest("33") == []                    # too few digits to be useful


def test_invalidate_rebuilds(idx):
    idx.suggest("x")
    CONTACTS.append(C(9, "Zed Zulu", "+13305551111"))
    try:
        assert idx.suggest("zed") == []
        idx.invalidate()
        assert names(idx.suggest("zed")) == ["Zed Zulu"]
    finally:
        CONTACTS.pop()


@pytest.mark.parametrize("desc,short", [
    ("Studio Display Analog Stereo", "Studio Display"),
    ("Studio Display Mono", "Studio Display"),
    ("Alder Lake PCH-P High Definition Audio Controller Headphones", "Built-in Headphones"),
    ("Alder Lake PCH-P High Definition Audio Controller Stereo Microphone", "Built-in Microphone"),
    ("Alder Lake PCH-P High Definition Audio Controller HDMI / DisplayPort 3 Output", "HDMI / DisplayPort 3"),
    ("Jabra Evolve2 65 Mono", "Jabra Evolve2 65"),
])
def test_friendly_device_names(desc, short):
    assert ad.friendly_name(desc) == short


def test_selection_label_unavailable_falls_back():
    devs = [ad.AudioDevice("", "System default"), ad.AudioDevice("spk", "Speakers")]
    assert ad.selection_label("", devs) == ("System default", True)
    assert ad.selection_label("spk", devs) == ("Speakers", True)
    text, ok = ad.selection_label("alsa_output.usb-Jabra.analog-stereo", devs)
    assert not ok and "unavailable" in text and text.startswith("System default")


def test_intelligence_registry_hides_unavailable():
    from core.intelligence import CallPanel, IntelligenceRegistry
    r = IntelligenceRegistry()
    calls = []
    r.changed.connect(lambda: calls.append(1))
    assert r.voice_provider() is None and r.call_panels() == []

    class P:
        ok = False
        def available(self): return self.ok
    p = P()
    r.set_voice_provider(p)
    assert r.voice_provider() is None
    p.ok = True
    assert r.voice_provider() is p
    r.add_call_panel(CallPanel("ivr", "Smart IVR", factory=lambda ctx: None, available=lambda: False))
    assert r.call_panels() == []
    assert len(calls) == 2


def test_registry_drops_deleted_receivers():
    from core.intelligence import IntelligenceRegistry
    r = IntelligenceRegistry()
    def dead():
        raise RuntimeError("wrapped C/C++ object has been deleted")
    r.changed.connect(dead)
    r.changed.emit()
    r.changed.emit()
    assert r.changed._slots == []
