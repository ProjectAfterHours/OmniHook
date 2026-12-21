"""Dictation through Speech Note (fake D-Bus; the note stands in for its settings file)."""
import sys

import pytest
from PyQt6.QtWidgets import QApplication

from core.services import dictation as d
from core.services.dictation import Dictation, new_part


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv[:1])


class FakeBus:
    def __init__(self, installed=True, running=True, state=d.IDLE, note="my own note"):
        self._installed, self._running, self.st = installed, running, state
        self.actions, self.launched = [], 0
        self.err = 0
        self.task = 1                         # hearing (3 while it gets ready)
        self.saved_note = note

    def installed(self):
        return self._installed

    def running(self):
        return self._running

    def launch(self):
        self.launched += 1
        self._running = True

    def state(self):
        return self.st if self._running else None

    def note(self):
        return self.saved_note

    def task_state(self):
        return self.task

    def invoke(self, action):
        self.actions.append(action)
        if self.err:
            return self.err
        if action == "start-listening":
            self.st = 7
        elif action in ("stop-listening", "cancel"):
            self.st = d.IDLE
        return 0


def make(qapp, **kw):
    bus = FakeBus(**kw)
    dic = Dictation(bus)
    got = []
    dic.text.connect(got.append)
    return dic, bus, got


def test_new_part():
    assert new_part("", " hello ") == "hello"
    assert new_part("hello", "hello") == ""
    assert new_part("my note", "my note On my way") == "On my way"
    assert new_part("start end", "start middle end") == "middle"      # at the cursor
    assert new_part("x", "x") == ""


def test_not_installed_is_off(qapp):
    dic, *_ = make(qapp, installed=False)
    assert not dic.available
    dic.toggle()
    assert dic.phase == "off"


def test_dictated_words_from_the_note(qapp):
    dic, bus, got = make(qapp)
    dic.toggle()
    assert dic.phase == "starting"
    dic._tick()                               # asks Speech Note
    assert dic.phase == "starting"            # not until it really hears
    dic._tick()
    assert dic.phase == "listening"
    assert bus.actions == ["start-listening"]
    dic._tick()                               # listening seen
    bus.saved_note = "my own note\nOn my way"  # Speech Note wrote it and saved
    bus.st = d.IDLE                           # and stopped after the sentence
    dic._tick()
    assert got == ["On my way"]
    assert dic.phase == "finishing"
    dic._tick()
    assert dic.phase == "idle"                # done as soon as the words arrived


def test_click_stop(qapp):
    dic, bus, got = make(qapp)
    dic.start()
    dic._tick()
    dic._tick()
    dic.toggle()
    assert bus.actions[-1] == "stop-listening" and dic.phase == "finishing"
    bus.saved_note += " Running late"
    dic._tick()
    assert got == ["Running late"] and dic.phase == "idle"


def test_nothing_heard_ends_after_wait(qapp):
    dic, bus, got = make(qapp)
    dic.start()
    dic._tick()
    dic._tick()
    dic.stop()
    dic._waited = d.FINISH_WAIT_S * 1000
    dic._tick()
    assert dic.phase == "idle" and got == []


def test_launches_speech_note_when_not_running(qapp):
    dic, bus, got = make(qapp, running=False)
    dic.start()
    dic._tick()
    dic._tick()
    assert bus.launched == 1
    assert dic.phase == "listening"


def test_waits_while_model_loads_then_gives_up(qapp):
    dic, bus, got = make(qapp, state=2)          # busy loading
    fails = []
    dic.failed.connect(fails.append)
    dic.start()
    dic._tick()
    assert dic.phase == "starting"
    dic._waited = d.START_WAIT_S * 1000
    dic._tick()
    assert dic.phase == "idle" and fails


def test_no_model_says_so(qapp):
    dic, bus, got = make(qapp, state=d.NOT_CONFIGURED)
    fails = []
    dic.failed.connect(fails.append)
    dic.start()
    dic._tick()
    assert dic.phase == "idle" and "model" in fails[0]


def test_speech_note_refusing_actions_explains_the_setting(qapp):
    dic, bus, got = make(qapp)
    bus.err = d.ACTIONS_OFF
    fails = []
    dic.failed.connect(fails.append)
    dic.start()
    dic._tick()
    assert dic.phase == "idle"
    assert "Allow external applications to invoke actions" in fails[0]


def test_cancel_throws_away(qapp):
    dic, bus, got = make(qapp)
    dic.start()
    dic._tick()
    dic.cancel()
    assert bus.actions[-1] == "cancel" and dic.phase == "idle"
    bus.saved_note += " later"
    assert got == []


def test_read_note_from_settings_file(qapp, tmp_path, monkeypatch):
    f = tmp_path / "settings.conf"
    f.write_text('[General]\nnote="Hello, there\\nsecond line"\n')
    monkeypatch.setattr(d, "SETTINGS_FILES", (tmp_path / "missing.conf", f))
    assert d.read_note() == "Hello, there\nsecond line"
    monkeypatch.setattr(d, "SETTINGS_FILES", (tmp_path / "missing.conf",))
    assert d.read_note() is None


def test_mic_level_from_samples():
    from audio.mic_level import level_from_samples
    assert level_from_samples([]) == 0.0
    assert level_from_samples([0] * 320) == 0.0
    quiet = level_from_samples([30, -30] * 160)
    loud = level_from_samples([12000, -12000] * 160)
    assert 0.0 <= quiet < 0.2 and loud > 0.9


def test_chimes_are_written(tmp_path, monkeypatch):
    from audio import chime
    import wave
    monkeypatch.setattr(chime, "CACHE", tmp_path)
    for name in ("start", "stop"):
        with wave.open(str(chime.path(name))) as w:
            assert w.getnframes() > 1000


def test_waits_until_speech_note_really_hears(qapp):
    dic, bus, got = make(qapp)
    bus.task = d.TASK_INITIALIZING            # loading the model, getting the mic
    dic.start()
    dic._tick()
    dic._tick()
    assert dic.phase == "starting"
    bus.task = 1
    dic._tick()
    assert dic.phase == "listening"


def test_cancel_while_getting_ready(qapp):
    dic, bus, got = make(qapp)
    bus.task = d.TASK_INITIALIZING
    dic.start()
    dic._tick()
    dic.toggle()                              # click again before it's ready
    assert dic.phase == "idle" and bus.actions[-1] == "cancel"


def test_never_ready_gives_up(qapp):
    dic, bus, got = make(qapp)
    bus.task = d.TASK_INITIALIZING
    fails = []
    dic.failed.connect(fails.append)
    dic.start()
    dic._tick()
    dic._waited = d.START_WAIT_S * 1000
    dic._tick()
    assert dic.phase == "idle" and fails and bus.actions[-1] == "cancel"
