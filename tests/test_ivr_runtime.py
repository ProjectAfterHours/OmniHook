"""PCM tap, menu store, phone-menu session and SCO tap hook."""
import sys
import threading
import time

import pytest
from PyQt6.QtWidgets import QApplication

from intelligence.ivr import Heard, InputPrompt, MenuOption, analyse
from intelligence.ivr_store import IvrStore
from intelligence.tap import PcmTap, TapWorker


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication(sys.argv[:1])


def test_tap_is_bounded_and_drops_oldest():
    t = PcmTap(max_seconds=0.1, rate=16000)            # 3200 bytes
    for i in range(10):
        t.offer(bytes([i]) * 640)
    data = t.read(0)
    assert len(data) <= 3200 and data[-1] == 9 and t.dropped >= 3200


def test_tap_offer_is_fast_even_with_no_consumer():
    t = PcmTap(max_seconds=1.0)
    chunk = b"\0" * 240
    start = time.perf_counter()
    for _ in range(20000):                              # ~60 s of mSBC frames
        t.offer(chunk)
    per = (time.perf_counter() - start) / 20000
    assert per < 50e-6                                  # far below the 7.5 ms frame time


def test_tap_disabled_ignores():
    t = PcmTap()
    t.enabled = False
    t.offer(b"x" * 100)
    assert t.read(0) == b""


def test_worker_feeds_and_stops():
    t = PcmTap()
    got = []
    w = TapWorker(t, got.append)
    w.start()
    t.offer(b"a" * 320)
    for _ in range(50):
        if got:
            break
        time.sleep(0.01)
    w.stop()
    assert got and got[0].startswith(b"a")


def test_worker_survives_nothing_but_stops_on_sink_error():
    t = PcmTap()
    w = TapWorker(t, lambda pcm: 1 / 0)
    w.start()
    t.offer(b"a" * 320)
    w._thread.join(1)
    assert not w._thread.is_alive()


def test_store_remember_and_recall(tmp_path):
    s = IvrStore(tmp_path / "ivr.db")
    s.remember("+18004624726", "", [MenuOption("1", "billing"), MenuOption("0", "agent", person=True),
                                    MenuOption("9", "repeat these options", repeat=True)])
    s.remember("+18004624726", "", [MenuOption("1", "billing and payments")])
    k = {o.key: o for o in s.known("+18004624726")}
    assert set(k) == {"0", "1"} and k["1"].label == "billing and payments" and k["1"].times_heard == 2
    assert k["0"].person
    assert s.known("+18004624726", "1") == []
    assert s.known("+18004624726", now=time.time() + 200 * 86400) == []   # stale
    assert s.forget("+18004624726") == 2 and s.count() == 0
    s.close()


class FakeRec:
    def __init__(self, texts):
        self.texts = list(texts)

    def accept(self, pcm):
        return bool(self.texts)

    def final(self):
        return self.texts.pop(0) if self.texts else ""


def test_session_live_then_remembered_and_path(qapp, tmp_path):
    from intelligence.ivr_session import IvrSession
    store = IvrStore(tmp_path / "ivr.db")
    s = IvrSession(lambda rate: FakeRec(["for billing press one to speak with an agent press zero"]),
                   "+18004624726", 16000, store=store)
    s.start()
    s.tap.offer(b"\0" * 320)
    for _ in range(100):
        qapp.processEvents()
        if s.options:
            break
        time.sleep(0.01)
    s.stop()
    assert [(o.key, o.live) for o in s.sorted_options()] == [("0", True), ("1", True)]
    assert s.options["0"].person
    s.key_pressed("1")
    assert s.path == "1" and s.options == {}
    # next call: the first menu is remembered
    s2 = IvrSession(lambda rate: FakeRec([]), "+18004624726", 16000, store=store)
    assert {o.key: o.live for o in s2.sorted_options()} == {"0": False, "1": False}
    s2.apply(analyse("for billing press one"))
    assert s2.options["1"].live and not s2.options["0"].live
    store.close()


def test_session_prompt_and_hold(qapp):
    from intelligence.ivr_session import IvrSession
    s = IvrSession(lambda rate: FakeRec([]), "", 16000, store=None)
    s.apply(analyse("please enter your account number followed by the pound key"))
    assert s.prompt.sensitive and s.prompt.terminator == "#"
    s.key_pressed("5")
    assert s.prompt is not None                          # typing the number
    s.key_pressed("#")
    assert s.prompt is None
    s.apply(analyse("please hold the estimated wait time is five minutes"))
    assert s.on_hold and s.wait_minutes == 5


def test_sco_bridge_tap_never_breaks_playback(monkeypatch):
    from audio.sco_bridge import SCOBridge
    b = SCOBridge()
    b._rate = 16000

    class P:
        class stdin:
            @staticmethod
            def fileno():
                return -1
            @staticmethod
            def write(d):
                pass
            @staticmethod
            def flush():
                pass
    b._play_proc = P()
    write, state = b._playback_writer()
    got = []
    b.rx_tap = got.append
    assert write(b"\1" * 240) and got == [b"\1" * 240]
    b.rx_tap = lambda pcm: 1 / 0                        # a broken listener…
    assert write(b"\2" * 240)                           # …doesn't stop audio
    assert b.rx_tap is None                             # and is removed



def test_read_menu_now_starts_for_this_call_only(qapp, tmp_path):
    """Off by default; 'Read phone menu' starts it for one call, not the next."""
    from unittest.mock import MagicMock
    from core.config import Config
    from core.state import AppState, CallInfo, CallPhase
    from intelligence.engine import IntelligenceEngine

    class Rec:
        def accept(self, pcm): return False
        def partial(self): return ""
        def final(self): return ""

    st = AppState()
    cfg = Config()
    cfg.intelligence.ivr_assist = False
    cfg.intelligence.learn_menus = False
    eng = IntelligenceEngine(MagicMock(), st, cfg, models_root=tmp_path)   # nothing registered
    eng.provider = MagicMock(new=lambda **kw: Rec())
    eng.ready = True
    taps = []
    eng.attach_audio(taps.append, lambda: 16000)
    assert not eng.can_read_menu_now()                     # no call
    st.set("call", CallInfo(phase=CallPhase.ACTIVE, number="+18004624726", direction="outgoing"))
    assert eng.ivr is None and eng.can_read_menu_now()     # setting off: not automatic
    eng.read_menu_now()
    assert eng.ivr is not None and callable(taps[-1]) and not eng.can_read_menu_now()
    st.set("call", CallInfo())
    assert eng.ivr is None and taps[-1] is None
    st.set("call", CallInfo(phase=CallPhase.ACTIVE, number="+18004624726", direction="outgoing"))
    assert eng.ivr is None                                 # next call asks again
    st.set("call", CallInfo())


def test_session_caption_redacts_and_panel_explains_no_options(qapp):
    from intelligence.ivr_session import IvrSession

    class Rec:
        def __init__(self): self.n = 0
        def accept(self, pcm): return False
        def partial(self): return ""
        def final(self): return ""

    s = IvrSession(lambda r: Rec(), "", 16000)
    s._on_heard("thank you for calling please say what you need")
    assert s.caption == "thank you for calling please say what you need" and not s.options
    s._on_partial("your account number is one two three four five six")
    assert "one two three" not in s.caption and s.caption.endswith("…")

    import types
    from ui.shell.components.ivr_panel import IvrPanel
    from PyQt6.QtCore import QObject, pyqtSignal

    class Eng(QObject):
        session_changed = pyqtSignal()
    eng = Eng()
    eng.ivr = s
    panel = IvrPanel(types.SimpleNamespace(), eng)
    s._on_heard("in a few words tell me why you're calling")      # 2nd phrase, no options
    assert not panel.caption.isHidden()
    assert "no \u201cpress a number\u201d choices" in panel.status.text()
    s._on_heard("for billing press one for technical support press two")
    assert len(panel.buttons) == 2 or panel.list.count() == 2
    s.stop()


def test_remembered_filler_labels_hidden(qapp, tmp_path):
    from intelligence.ivr import MenuOption
    from intelligence.ivr_session import IvrSession
    st = IvrStore(tmp_path / "ivr.db")
    st.remember("+18004633339", "", [MenuOption("1", "sorry"), MenuOption("3", "shipment status")])

    class Rec:
        def accept(self, p): return False
        def partial(self): return ""
        def final(self): return ""
    s = IvrSession(lambda r: Rec(), "+18004633339", 16000, store=st)
    assert [o.key for o in s.sorted_options()] == ["3"]
    s.stop()


def test_session_reads_partials_live_and_across_phrases(qapp, tmp_path):
    from intelligence.ivr_session import IvrSession

    class Rec:
        def accept(self, p): return False
        def partial(self): return ""
        def final(self): return ""
    st = IvrStore(tmp_path / "ivr.db")
    s = IvrSession(lambda r: Rec(), "+18004633339", 16000, store=st)
    s._on_partial("three shipments status and delivery information for billing and payments for")
    assert sorted(s.options) == ["3", "4"]                     # shown while still speaking
    assert st.known("+18004633339", "") == []                  # not saved yet
    # the phrase ends mid-menu; the next one carries on
    s._on_heard("three shipments status and delivery information for billing and payments")
    s._on_heard("five find a fedex location six get rates or seven more")
    assert {k: o.label for k, o in s.options.items()} == {
        "3": "shipments status and delivery information", "4": "billing and payments",
        "5": "find a fedex location", "6": "get rates", "7": "more"}
    assert len(st.known("+18004633339", "")) == 5               # saved once phrases ended
    s.key_pressed("3")
    assert not s._recent                                       # next menu starts fresh
    s.stop()


def test_learning_mode_writes_review_and_script_reads_it(qapp, tmp_path):
    import json, subprocess
    from intelligence.ivr_session import IvrSession

    class Rec:
        def accept(self, p): return False
        def partial(self): return ""
        def final(self): return ""
    rd = tmp_path / "review"
    s = IvrSession(lambda r: Rec(), "+18004633339", 16000, review_dir=rd)
    s._on_heard("three shipments status and delivery information for billing and payments")
    s._on_heard("your account number is one two three four five six seven")
    s._on_partial("five find a fedex location six get")
    s.key_pressed("4")
    s.stop()
    files = list(rd.glob("*_18004633339.json"))
    assert len(files) == 1
    rec = json.loads(files[0].read_text())
    heard = [e for e in rec["events"] if "heard" in e]
    assert heard[0]["read"] == [["3", "shipments status and delivery information"],
                                ["4", "billing and payments"]]
    assert "one two three" not in json.dumps(rec)              # digit runs blanked
    pressed = [e for e in rec["events"] if "pressed" in e][0]
    assert pressed["pressed"] == "4" and pressed["shown_as"] == "billing and payments"
    out = subprocess.run([sys.executable, "scripts/ivr_review.py", str(files[0])],
                         capture_output=True, text=True, check=True).stdout
    assert "PRESSED 4" in out and "billing and payments" in out


def test_no_review_without_learning_mode(qapp, tmp_path):
    from intelligence.ivr_session import IvrSession

    class Rec:
        def accept(self, p): return False
        def partial(self): return ""
        def final(self): return ""
    s = IvrSession(lambda r: Rec(), "+18004633339", 16000)
    s._on_heard("for billing press one")
    s.stop()
    assert s.review == [] and not (tmp_path / "review").exists()


def test_learning_mode_is_developer_only(qapp, tmp_path, monkeypatch):
    from unittest.mock import MagicMock
    from core.config import Config
    from core.state import AppState
    from intelligence.engine import IntelligenceEngine
    monkeypatch.delenv("HANDSFREE_IVR_LEARNING", raising=False)
    cfg = Config()
    eng = IntelligenceEngine(MagicMock(), AppState(), cfg, models_root=tmp_path)
    assert not eng.learning_mode()
    cfg.intelligence.save_transcripts = True                 # the old log option doesn't turn it on
    assert not eng.learning_mode()
    monkeypatch.setenv("HANDSFREE_IVR_LEARNING", "1")        # main.py --ivr-learning
    assert eng.learning_mode()
    monkeypatch.delenv("HANDSFREE_IVR_LEARNING")
    cfg.intelligence.dev_learning = True                     # config.toml
    assert eng.learning_mode()


# Phrases from a real learning-mode call to FedEx (2026-12-18 16:30), in order.
FEDEX_1630 = [
    "sorry about that let's try something different what can i help you with you can say schedule of "
    "pick up get a shipment from a fedex location shipments status than delivery information billing and payments",
    "find a fedex location get rates for say more option",
    "sorry please choose one of the following options or t and the corresponding number one schedule of "
    "pick up from my address",
    "to pick up my package from a fedex location",
    "three shipments status and delivery information for billing and payments",
    "five find a fedex location",
    "six get rates or seven more options",
]


def test_fedex_learning_call_reads_all_seven(qapp):
    from intelligence.ivr_session import IvrSession

    class Rec:
        def accept(self, p): return False
        def partial(self): return ""
        def final(self): return ""
    s = IvrSession(lambda r: Rec(), "+18004633339", 16000)
    for text in FEDEX_1630:
        s._on_heard(text)
    s._on_partial("sorry i still didn't get that please t and the number of the option you'd like")
    got = {k: o.label for k, o in s.options.items()}
    assert got == {"1": "schedule of pick up from my address",
                   "2": "pick up my package from a fedex location",
                   "3": "shipments status and delivery information",
                   "4": "billing and payments", "5": "find a fedex location",
                   "6": "get rates", "7": "more options"}
    s.stop()


def test_choose_one_of_is_not_a_key():
    from intelligence.ivr import parse_menu
    assert parse_menu("find a fedex location get rates for say more option sorry please "
                      "choose one of the following options") == []


def test_panel_shows_spoken_choices(qapp):
    import types
    from PyQt6.QtCore import QObject, pyqtSignal
    from intelligence.ivr_session import IvrSession
    from ui.shell.components.ivr_panel import IvrPanel

    class Rec:
        def accept(self, p): return False
        def partial(self): return ""
        def final(self): return ""

    class Eng(QObject):
        session_changed = pyqtSignal()
    s = IvrSession(lambda r: Rec(), "", 16000)
    eng = Eng()
    eng.ivr = s
    panel = IvrPanel(types.SimpleNamespace(), eng)
    s._on_heard(FEDEX_1630[0])
    s._on_heard(FEDEX_1630[1])
    assert not panel.say.isHidden()
    assert "\u201cBilling and payments\u201d" in panel.say.text()
    assert "\u201cFind a fedex location\u201d" in panel.say.text()
    assert "understands speech" in panel.status.text()
    s.key_pressed("1")                     # not an offered key: list stays
    for t in FEDEX_1630[2:]:
        s._on_heard(t)
    assert len(panel.buttons) == 7 or panel.list.count() == 7
    s.key_pressed("7")                     # new menu: choices clear
    assert s.say == [] and panel.say.isHidden()
    s.stop()
