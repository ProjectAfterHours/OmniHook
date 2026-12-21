"""Dictation through Speech Note (fake D-Bus and clipboard)."""
import sys

import pytest
from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QApplication

from core.services import dictation as d
from core.services.dictation import Dictation, new_part


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv[:1])


class FakeClip(QObject):
    dataChanged = pyqtSignal()

    def __init__(self, text=""):
        super().__init__()
        self._t = text

    def text(self):
        return self._t

    def setText(self, t):
        self._t = t
        self.dataChanged.emit()


class FakeBus:
    def __init__(self, installed=True, running=True, state=d.IDLE):
        self._installed, self._running, self.st = installed, running, state
        self.actions, self.launched = [], 0
        self.err = 0

    def installed(self):
        return self._installed

    def running(self):
        return self._running

    def launch(self):
        self.launched += 1
        self._running = True

    def state(self):
        return self.st if self._running else None

    def invoke(self, action):
        self.actions.append(action)
        if action == "start-listening-clipboard":
            self.st = 5
        elif action in ("stop-listening", "cancel"):
            self.st = d.IDLE
        return self.err


def make(qapp, **kw):
    clip = FakeClip("copied before")
    bus = FakeBus(**kw)
    dic = Dictation(clip, bus)
    got = []
    dic.text.connect(got.append)
    return dic, bus, clip, got


def test_new_part():
    assert new_part("", " hello ") == "hello"
    assert new_part("hello", "hello") == ""
    assert new_part("hello", "hello there") == "there"
    assert new_part("copied before", "on my way") == "on my way"
    assert new_part("x", "") == ""


def test_not_installed_is_off(qapp):
    dic, *_ = make(qapp, installed=False)
    assert not dic.available
    dic.toggle()
    assert dic.phase == "off"


def test_dictate_types_text_and_restores_clipboard(qapp):
    dic, bus, clip, got = make(qapp)
    dic.toggle()
    assert dic.phase == "starting"            # waits for the start chime
    dic._tick()
    assert dic.phase == "listening"
    assert bus.actions == ["start-listening-clipboard"]
    clip.setText("On my way")                 # Speech Note puts the words there
    assert got == ["On my way"]
    dic.toggle()                              # click again: stop
    assert dic.phase == "finishing"
    assert bus.actions[-1] == "stop-listening"
    dic._waited = d.FINISH_WAIT_S * 1000
    dic._tick()
    assert dic.phase == "idle"
    assert clip.text() == "copied before"     # put back
    assert got == ["On my way"]               # putting it back isn't dictation


def test_cumulative_clipboard_only_adds_new_words(qapp):
    dic, bus, clip, got = make(qapp)
    dic.start()
    dic._tick()
    clip.setText("Running late")
    clip.setText("Running late be there at six")
    assert got == ["Running late", "be there at six"]


def test_launches_speech_note_when_not_running(qapp):
    dic, bus, clip, got = make(qapp, running=False)
    dic.start()
    dic._tick()
    assert bus.launched == 1
    assert dic.phase == "listening"


def test_waits_while_model_loads_then_gives_up(qapp):
    dic, bus, clip, got = make(qapp, state=2)          # busy loading
    fails = []
    dic.failed.connect(fails.append)
    dic.start()
    assert dic.phase == "starting"
    dic._waited = d.START_WAIT_S * 1000
    dic._tick()
    assert dic.phase == "idle" and fails


def test_no_model_says_so(qapp):
    dic, bus, clip, got = make(qapp, state=d.NOT_CONFIGURED)
    fails = []
    dic.failed.connect(fails.append)
    dic.start()
    dic._tick()
    assert dic.phase == "idle" and "model" in fails[0]


def test_cancel_throws_away_and_ignores_later_clipboard(qapp):
    dic, bus, clip, got = make(qapp)
    dic.start()
    dic._tick()
    dic.cancel()
    assert bus.actions[-1] == "cancel" and dic.phase == "idle"
    clip.setText("something copied later")
    assert got == []


def test_clipboard_copied_by_person_meanwhile_is_kept(qapp):
    dic, bus, clip, got = make(qapp)
    dic.start()
    dic._tick()
    clip.setText("Hello")
    dic.stop()
    clip._t = "copied by hand"                # changed without our notice
    dic._waited = d.FINISH_WAIT_S * 1000
    dic._tick()
    assert clip.text() == "copied by hand"


def test_stops_by_itself_after_a_pause(qapp):
    dic, bus, clip, got = make(qapp)
    dic.start()
    dic._tick()
    dic._tick()                               # listening (state 5) seen
    bus.st = d.IDLE                           # Speech Note finished the sentence
    dic._tick()
    assert dic.phase == "finishing"


def test_speech_note_refusing_actions_explains_the_setting(qapp):
    dic, bus, clip, got = make(qapp)
    bus.err = d.ACTIONS_OFF
    fails = []
    dic.failed.connect(fails.append)
    dic.start()
    dic._tick()
    assert dic.phase == "idle"
    assert "Allow external applications to invoke actions" in fails[0]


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
