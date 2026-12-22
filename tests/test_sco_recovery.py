"""A phone-opened audio link that dies before/at answer must not give a silent call."""
import os
import socket
import threading
import time

import audio.manager as am
import audio.sco_bridge as sb


def test_fd_alive_detects_closed_peer():
    a, b = socket.socketpair()
    # socketpair isn't SCO, so the options check fails: stub it to test the poll part
    orig = sb.sco_fd_alive
    assert not orig(-1)
    b.close()
    assert not orig(a.fileno())                         # peer hung up → dead
    a.close()


class FakeBridge:
    def __init__(self):
        self.is_running = False
        self.started_fd = []
        self.started_here = []
        self.on_link_lost = None

    def start_with_fd(self, fd, codec, out, inp):
        self.started_fd.append(fd)
        self.is_running = True
        return True

    def start(self, **kw):
        self.started_here.append(kw["codec"])
        self.is_running = True
        return True

    def stop(self):
        self.is_running = False

    def link_info(self):
        return {}


def manager(monkeypatch):
    monkeypatch.setattr(am, "SCOBridge", FakeBridge)
    m = am.AudioManager()
    m._device_path = "/org/bluez/hci0/dev_0A_1B_2C_3D_4E_5F"
    monkeypatch.setattr(m, "_apply_volume", lambda: None)
    return m


def test_dead_pending_link_falls_back_to_our_side(monkeypatch):
    m = manager(monkeypatch)
    a, b = socket.socketpair()
    fd = os.dup(a.fileno())
    a.close()
    m._on_sco_accepted(fd, m.CODEC_MSBC)                 # opened while ringing
    monkeypatch.setattr(am, "sco_fd_alive", lambda f: False)   # …and closed again
    m.on_call_started(m.CODEC_MSBC)
    assert m._bridge.started_fd == [] and m._bridge.started_here == [m.CODEC_MSBC]
    b.close()


def test_live_pending_link_is_used(monkeypatch):
    m = manager(monkeypatch)
    a, b = socket.socketpair()
    fd = os.dup(a.fileno())
    m._on_sco_accepted(fd, m.CODEC_MSBC)
    monkeypatch.setattr(am, "sco_fd_alive", lambda f: True)
    m.on_call_started(m.CODEC_MSBC)
    assert m._bridge.started_fd == [fd] and m._bridge.started_here == []
    a.close(); b.close()


def test_early_drop_recovers_once(monkeypatch):
    m = manager(monkeypatch)
    m.REOPEN_GRACE_S = 0.05
    monkeypatch.setattr(am, "sco_fd_alive", lambda f: True)
    m._on_sco_accepted(os.dup(0), m.CODEC_MSBC)
    m.on_call_started(m.CODEC_MSBC)
    m._bridge.is_running = False                          # link died at once
    m._on_link_lost("send failed", 0.1)
    time.sleep(0.2)
    assert m._bridge.started_here == [m.CODEC_MSBC]
    m._bridge.is_running = False
    m._on_link_lost("send failed", 0.1)                   # only once per call
    time.sleep(0.2)
    assert m._bridge.started_here == [m.CODEC_MSBC]


def test_late_drop_is_left_alone(monkeypatch):
    """Audio moved to the handset mid-call: don't pull it back."""
    m = manager(monkeypatch)
    m.REOPEN_GRACE_S = 0.05
    m._call_wanted = True
    m._on_link_lost("remote closed", 45.0)
    time.sleep(0.2)
    assert m._bridge.started_here == []


def test_phone_reopening_itself_wins(monkeypatch):
    m = manager(monkeypatch)
    m.REOPEN_GRACE_S = 0.1
    m._call_wanted = True
    m._on_link_lost("send failed", 0.2)
    m._on_sco_accepted(os.dup(0), m.CODEC_MSBC)          # phone reopens within the grace
    time.sleep(0.3)
    assert m._bridge.started_here == []


def test_no_recovery_after_call_ended(monkeypatch):
    m = manager(monkeypatch)
    m.REOPEN_GRACE_S = 0.1
    m._call_wanted = True
    m._on_link_lost("send failed", 0.2)
    m.on_call_ended()
    time.sleep(0.3)
    assert m._bridge.started_here == []


def test_bridge_reports_link_lost_with_runtime(monkeypatch):
    b = sb.SCOBridge()
    got = []
    b.on_link_lost = lambda why, ran: got.append((why, ran))
    b._running = True
    b._started_at = time.monotonic() - 0.5
    monkeypatch.setattr(b, "_stop_if_current", lambda gen: None)
    b._on_link_closed("send failed")
    for _ in range(50):
        if got:
            break
        time.sleep(0.01)
    assert got and got[0][0] == "send failed" and 0.4 < got[0][1] < 2


def test_fd_alive_true_for_open_socket_without_sco_options():
    """A just-opened link may not report SCO options yet; it's still alive."""
    a, b = socket.socketpair()
    assert sb.sco_fd_alive(a.fileno())
    b.sendall(b"x")                                      # readable data isn't an error
    assert sb.sco_fd_alive(a.fileno())
    a.close(); b.close()


def test_connects_from_here_after_one_second_when_the_phone_doesnt(monkeypatch):
    """A phone that leaves the audio link to us (standard-voice calls) keeps
    the call on its own speaker while we wait, so the wait is about 1 s."""
    m = manager(monkeypatch)
    t0 = time.monotonic()
    m.on_call_started(m.CODEC_CVSD)
    waited = time.monotonic() - t0
    assert m._bridge.started_here == [m.CODEC_CVSD]
    assert 0.9 <= waited < 1.5


def test_phone_opened_link_is_used_without_waiting(monkeypatch):
    m = manager(monkeypatch)
    monkeypatch.setattr(am, "sco_fd_alive", lambda f: True)
    a, b = socket.socketpair()
    fd = os.dup(a.fileno())
    m._on_sco_accepted(fd, m.CODEC_MSBC)
    t0 = time.monotonic()
    m.on_call_started(m.CODEC_MSBC)
    assert time.monotonic() - t0 < 0.5
    assert m._bridge.started_fd == [fd] and m._bridge.started_here == []
    a.close(); b.close()


def test_stuck_connect_gives_up_and_dumps_threads(monkeypatch, tmp_path, caplog):
    m = manager(monkeypatch)
    release = threading.Event()
    m._bridge.start = lambda **kw: release.wait(5) or False     # hangs like at 08:54
    monkeypatch.setattr(m, "CONNECT_LIMIT_S", 0.2)
    dumped = []
    monkeypatch.setattr(am, "_dump_threads", lambda: dumped.append(1) or "crash.log")
    t0 = time.monotonic()
    with caplog.at_level("ERROR"):
        m._connect_from_here(m.CODEC_MSBC)
    release.set()
    assert time.monotonic() - t0 < 2
    assert dumped == [1] and "stuck" in caplog.text and not m._active


def test_dump_threads_writes_stacks(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".config" / "omnihook").mkdir(parents=True)
    path = am._dump_threads()
    text = open(path).read()
    assert "Stuck call audio" in text and "test_dump_threads_writes_stacks" in text


def test_asks_the_phone_first_and_uses_its_link(monkeypatch):
    m = manager(monkeypatch)
    monkeypatch.setattr(m, "PHONE_LINK_WAIT_S", 0.05)
    asked = []

    def ask():
        asked.append(1)
        a, b = socket.socketpair()
        threading.Timer(0.1, lambda: m._on_sco_accepted(os.dup(a.fileno()), m.CODEC_CVSD)).start()
    m.request_audio = ask
    m.on_call_started(m.CODEC_MSBC)
    assert asked == [1]
    assert len(m._bridge.started_fd) == 1 and m._bridge.started_here == []


def test_opens_from_here_with_the_codec_the_phone_picked_meanwhile(monkeypatch):
    m = manager(monkeypatch)
    monkeypatch.setattr(m, "PHONE_LINK_WAIT_S", 0.05)
    monkeypatch.setattr(m, "ASK_PHONE_WAIT_S", 0.2)
    m.request_audio = lambda: m.set_codec(m.CODEC_CVSD)     # phone answers +BCS: 1, no link
    m.on_call_started(m.CODEC_MSBC)
    assert m._bridge.started_here == [m.CODEC_CVSD]


def test_speaker_volume_put_back_after_the_call(monkeypatch):
    """The call volume is for the call only: music and video afterwards play at
    the volume the speaker had before."""
    monkeypatch.setattr(am, "SCOBridge", FakeBridge)
    m = am.AudioManager()
    m._call_output_sink = "spk"
    ran = []
    monkeypatch.setattr(m, "_run", lambda cmd: ran.append(cmd))
    monkeypatch.setattr(am, "_sink_volume", lambda sink: 100)
    m._active = True
    m._apply_volume()
    m.set_call_volume(60)                                # changed during the call
    assert ran[-1] == ["pactl", "set-sink-volume", "spk", "60%"]
    m.on_call_ended()
    assert ran[-1] == ["pactl", "set-sink-volume", "spk", "100%"]
    ran.clear()
    m.on_call_ended()                                    # nothing more to put back
    assert ran == []


def test_unknown_speaker_volume_left_alone(monkeypatch):
    monkeypatch.setattr(am, "SCOBridge", FakeBridge)
    m = am.AudioManager()
    ran = []
    monkeypatch.setattr(m, "_run", lambda cmd: ran.append(cmd))
    monkeypatch.setattr(am, "_sink_volume", lambda sink: None)
    m._active = True
    m._apply_volume()
    m.on_call_ended()
    assert ran == [["pactl", "set-sink-volume", "@DEFAULT_SINK@", "80%"]]
