"""Speech model install/remove, voice-dial provider and engine (no audio, no network)."""
import io
import time
import types
import sys
import threading
import zipfile
from types import SimpleNamespace

import pytest
from PyQt6.QtWidgets import QApplication

from core.intelligence import DialIntent, VoiceState, registry
from intelligence import models
from intelligence.intents import ContactRef

SPEC = models.ModelSpec("t", "Test", "https://example.invalid/m.zip", "m-1", 1)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication(sys.argv[:1])


def make_zip(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in entries:
            z.writestr(name, data)
    return buf.getvalue()


class FakeResp(io.BytesIO):
    def __init__(self, data):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


GOOD = [("m-1/am/final.mdl", b"x" * 10), ("m-1/conf/model.conf", b"y"), ("m-1/README", b"r")]


def test_install_and_remove(tmp_path):
    prog = []
    p = models.install(SPEC, tmp_path, progress=lambda d, t: prog.append((d, t)),
                       opener=lambda url, timeout: FakeResp(make_zip(GOOD)))
    assert p == tmp_path / "m-1" and models.model_installed(SPEC, tmp_path)
    assert prog and prog[-1][0] == prog[-1][1]
    assert [x.name for x in tmp_path.iterdir()] == ["m-1"]          # temp dir cleaned up
    assert models.remove(SPEC, tmp_path) and not models.model_installed(SPEC, tmp_path)


@pytest.mark.parametrize("bad", [
    [("../evil", b"x")], [("/etc/evil", b"x")], [("other/am/x", b"x")],
    [("m-1/../../evil", b"x")],
])
def test_install_rejects_unsafe_archives(tmp_path, bad):
    with pytest.raises(models.InstallError):
        models.install(SPEC, tmp_path, opener=lambda url, timeout: FakeResp(make_zip(GOOD + bad)))
    assert not (tmp_path.parent / "evil").exists()
    assert not models.model_installed(SPEC, tmp_path)


def test_install_rejects_non_model_and_garbage(tmp_path):
    with pytest.raises(models.InstallError):
        models.install(SPEC, tmp_path, opener=lambda u, timeout: FakeResp(make_zip([("m-1/x", b"1")])))
    with pytest.raises(models.InstallError):
        models.install(SPEC, tmp_path, opener=lambda u, timeout: FakeResp(b"not a zip"))


def test_install_cancel(tmp_path):
    ev = threading.Event()
    ev.set()
    with pytest.raises(models.InstallError, match="Cancelled"):
        models.install(SPEC, tmp_path, cancel=ev, opener=lambda u, timeout: FakeResp(make_zip(GOOD)))


# ── voice dial ──
class FakeProvider:
    def __init__(self, ok=True):
        self.ok = ok

    def available(self):
        return self.ok

    def new(self, grammar=None):
        return object()


REFS = [ContactRef(1, "Bob Chen", (("Mobile", "+12165550123"), ("Work", "+12165550999"))),
        ContactRef(3, "Bob Smith", (("Home", "+13305550777"),))]


def make_voice(qapp, heard, in_call=False, monkeypatch=None):
    from intelligence import mic
    from intelligence.voice_dial import VoiceDial
    if monkeypatch:
        monkeypatch.setattr(mic, "available", lambda: True)
    v = VoiceDial(FakeProvider(), contacts=lambda: REFS, input_device=lambda: "mic",
                  in_call=lambda: in_call, listen=lambda rec, **k: heard)
    got, states = [], []
    v.intent.connect(got.append)
    v.state_changed.connect(states.append)
    return v, got, states


def run(qapp, v):
    v.start()
    v._thread.join(2)
    for _ in range(5):
        qapp.processEvents()


def test_voice_number(qapp, monkeypatch):
    v, got, states = make_voice(qapp, "dial five five five one two one two", monkeypatch=monkeypatch)
    run(qapp, v)
    assert got[0].number == "5551212" and got[0].needs_confirmation
    assert states[:4] == [VoiceState.STARTING, VoiceState.LISTENING, VoiceState.PROCESSING, VoiceState.CONFIRM]


def test_voice_contact_with_type(qapp, monkeypatch):
    v, got, _ = make_voice(qapp, "call bob chen at work", monkeypatch=monkeypatch)
    run(qapp, v)
    assert (got[0].number, got[0].contact_id, got[0].label) == ("+12165550999", 1, "Work")


def test_voice_missing_type_says_so(qapp, monkeypatch):
    v, got, _ = make_voice(qapp, "call bob smith on mobile", monkeypatch=monkeypatch)
    run(qapp, v)
    assert got[0].number == "+13305550777" and "No mobile number" in got[0].note


def test_voice_ambiguous_offers_choice(qapp, monkeypatch):
    v, got, states = make_voice(qapp, "call bob", monkeypatch=monkeypatch)
    run(qapp, v)
    assert got[0].number == "" and set(got[0].candidates) == {1, 3} and got[0].query == "bob"
    assert VoiceState.CHOOSE_CONTACT in states


def test_voice_unknown_fails(qapp, monkeypatch):
    v, got, states = make_voice(qapp, "what's the weather", monkeypatch=monkeypatch)
    run(qapp, v)
    assert got == [] and states[-1] == VoiceState.FAILED


def test_voice_refuses_during_call(qapp, monkeypatch):
    v, got, states = make_voice(qapp, "call bob chen", in_call=True, monkeypatch=monkeypatch)
    v.start()
    assert v._thread is None and states == [VoiceState.FAILED]


# ── engine ──
def make_engine(qapp, tmp_path, voice_dial=True):
    from core.state import AppState
    from intelligence.engine import IntelligenceEngine
    from intelligence import mic
    cfg = SimpleNamespace(intelligence=SimpleNamespace(voice_dial=voice_dial, ivr_assist=False,
                                                       save_transcripts=False, learn_menus=True))
    contacts = SimpleNamespace(all=lambda: [])
    e = IntelligenceEngine(contacts, AppState(), cfg, models_root=tmp_path)
    e.spec = SPEC
    from intelligence.recognizer import VoskProvider
    e.provider = VoskProvider(models.model_path(SPEC, tmp_path))
    e.voice._provider = e.provider
    return e


def test_engine_registers_only_when_ready_and_enabled(qapp, tmp_path, monkeypatch):
    from intelligence import mic
    monkeypatch.setattr(mic, "available", lambda: True)
    monkeypatch.setattr(models, "engine_version", lambda: "0.3.45")
    registry.set_voice_provider(None)
    e = make_engine(qapp, tmp_path)
    e.apply()
    assert registry.voice_provider() is None                    # no model yet
    models.install(SPEC, tmp_path, opener=lambda u, timeout: FakeResp(make_zip(GOOD)))
    e.apply()
    assert registry.voice_provider() is e.voice
    e.set_option("voice_dial", False)
    assert registry.voice_provider() is None
    e.set_option("voice_dial", True)
    e.remove()
    assert registry.voice_provider() is None and not e.status().model
    registry.set_voice_provider(None)


def test_entry_shows_choices_for_ambiguous_voice(qapp):
    from core.state import AppState
    from ui.shell.components.number_entry import NumberEntry
    st = AppState()
    ctx = SimpleNamespace(state=st, contacts=SimpleNamespace(get=lambda i: None), fmt=lambda n: n,
                          command=lambda *a: None, cfg=None, suggestions=None, audio_devices=None)
    e = NumberEntry(ctx)
    e.apply_voice_intent(DialIntent(candidates=(1, 3), transcript="call bob", query="bob"))
    assert e.raw() == "bob" and e.is_name_query() and e.source == "voice"
    assert e.voice_intent is not None


def test_engine_ivr_lifecycle_and_panel(qapp, tmp_path, monkeypatch):
    import time as _t
    from core.state import CallInfo, CallPhase
    from intelligence import mic
    from intelligence.ivr import analyse
    import core.config as cc
    monkeypatch.setattr(mic, "available", lambda: True)
    monkeypatch.setattr(models, "engine_version", lambda: "0.3.45")
    monkeypatch.setattr(cc, "CONFIG_DIR", tmp_path)
    registry.clear()
    e = make_engine(qapp, tmp_path)
    models.install(SPEC, tmp_path, opener=lambda u, timeout: FakeResp(make_zip(GOOD)))

    class Rec:
        def accept(self, pcm):
            return False

        def final(self):
            return ""
    e.provider.new = lambda grammar=None, rate=16000: Rec()
    taps = []
    e.attach_audio(taps.append, lambda: 16000)
    st = e.state
    st.set("call", CallInfo(phase=CallPhase.ACTIVE, number="+18004624726", started_at=_t.monotonic()))
    assert e.ivr is None                                   # off by default
    e.cfg.intelligence.ivr_assist = True
    st.set("call", CallInfo(phase=CallPhase.IDLE))
    st.set("call", CallInfo(phase=CallPhase.ACTIVE, number="+18004624726", started_at=_t.monotonic()))
    assert e.ivr is not None and callable(taps[-1])
    assert [p.key for p in registry.call_panels()] == ["ivr"]
    # panel
    from ui.shell.components.ivr_panel import IvrPanel
    sent = []
    ctx = SimpleNamespace(command=lambda *a: sent.append(a))
    panel = IvrPanel(ctx, e)
    e.ivr.apply(analyse("for billing press one to speak with a representative press zero"))
    assert set(panel.buttons) == {"0", "1"}
    panel.buttons["0"].click()
    assert sent == [("dtmf", "0")]
    # pressing a key moves to the next menu
    import dataclasses
    st.set("call", dataclasses.replace(st.call, dtmf="1"))
    assert e.ivr.path == "1"
    st.set("call", CallInfo(phase=CallPhase.IDLE))
    assert e.ivr is None and taps[-1] is None and registry.call_panels() == []
    assert panel.status.text() == "Phone menu assistant is off"
    registry.clear()


def test_voice_says_listening_only_once_mic_is_open(qapp):
    """First use loads the model and opens the mic: show 'starting' until then."""
    import threading
    from core.intelligence import VoiceState
    from intelligence import mic
    from intelligence.voice_dial import VoiceDial

    class Proc:
        def __init__(self, *a, **k):
            self.stdout = self
            self.n = 0
        def read(self, n):
            gate.wait(2)
            self.n += 1
            return b"\0" * n if self.n < 3 else b""
        def terminate(self): pass
        def wait(self, timeout=None): pass

    class Rec:
        def accept(self, d): return False
        def partial(self): return ""
        def final(self): return ""

    gate = threading.Event()
    seen = []
    listen = lambda rec, **kw: mic.listen(rec, popen=Proc, **kw)
    listen.supports_on_open = True
    v = VoiceDial(types.SimpleNamespace(new=lambda: Rec()), contacts=lambda: [],
                  input_device=lambda: "", in_call=lambda: False, listen=listen)
    v.state_changed.connect(seen.append)
    v.start()
    qapp.processEvents()
    assert v.state == VoiceState.STARTING                # mic not delivering yet
    gate.set()
    for _ in range(200):
        qapp.processEvents()
        if VoiceState.FAILED in seen:
            break
        time.sleep(0.01)
    assert seen[:3] == [VoiceState.STARTING, VoiceState.LISTENING, VoiceState.PROCESSING] or \
        seen[:2] == [VoiceState.STARTING, VoiceState.LISTENING]
    assert VoiceState.FAILED in seen                     # heard nothing


def test_warm_preloads_model(qapp):
    import threading
    from intelligence.voice_dial import VoiceDial
    loaded = threading.Event()
    v = VoiceDial(types.SimpleNamespace(load=loaded.set, new=lambda: None), contacts=lambda: [],
                  input_device=lambda: "", in_call=lambda: False)
    v.warm()
    assert loaded.wait(2)
