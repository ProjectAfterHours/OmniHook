"""End-to-end tests of the SCO I/O loops over a fake SCO socket (socketpair)."""
import math
import socket
import struct
import subprocess
import threading
import time

import pytest

import audio.msbc as msbc
from audio.sco_bridge import SCOBridge, _MicBuffer


def _sine(n_samples, rate, freq=440.0):
    return b"".join(
        struct.pack("<h", int(8000 * math.sin(2 * math.pi * freq * i / rate)))
        for i in range(n_samples)
    )


def _bridge(rate, tmp_path):
    a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    out = open(tmp_path / "play.raw", "wb")
    play = subprocess.Popen(["cat"], stdin=subprocess.PIPE, stdout=out)
    br = SCOBridge()
    br._sco_sock = a
    br._play_proc = play
    br._rec_proc = None
    br._rate = rate
    br._sco_mtu = 0
    br._mic = _MicBuffer(rate * 2 * 60 // 1000)
    br._running = True
    return br, b, play, out


def _finish(br, play, out):
    br._running = False
    time.sleep(0.7)            # let the loop notice (0.5 s recv timeout)
    play.stdin.close()
    play.wait(timeout=2)
    out.close()


@pytest.mark.skipif(not msbc.AVAILABLE, reason="libsbc not installed")
def test_msbc_frames_split_across_odd_packets(tmp_path):
    br, phone, play, out = _bridge(msbc.RATE, tmp_path)
    br._mic.push(_sine(1600, msbc.RATE))

    enc = msbc.MSBCCodec()
    pcm = _sine(msbc.SAMPLES * 50, msbc.RATE)
    stream = b"".join(enc.encode(pcm[i:i + msbc.PCM_BYTES])
                      for i in range(0, len(pcm), msbc.PCM_BYTES))
    enc.close()

    t = threading.Thread(target=br._io_loop_msbc,
                         args=(msbc.MSBCCodec(), msbc.MSBCCodec()), daemon=True)
    # queue some stale audio first: it must be discarded, not played late
    phone.send(b"\x55" * 72)
    time.sleep(0.05)
    t.start()
    time.sleep(0.1)

    sent = replies = 0
    tx = bytearray()
    for i in range(0, len(stream), 72):        # 72-byte USB-style chunks
        chunk = stream[i:i + 72]
        phone.send(chunk)
        sent += len(chunk)
        tx += phone.recv(1024)
        replies += 1

    _finish(br, play, out)
    t.join(timeout=2)

    # TX is paced by RX: same number of bytes back as we sent
    assert len(tx) == sent
    # TX stream is valid H2-framed mSBC
    assert tx[0] == 0x01 and tx[2:5] == b"\xad\x00\x00"
    dec = msbc.MSBCCodec()
    assert dec.decode(bytes(tx[0:60])) is not None
    dec.close()

    played = (tmp_path / "play.raw").read_bytes()
    prefill = msbc.RATE * 2 * 40 // 1000
    # all 50 frames decoded (last partial batch may stay unflushed: <= 20 ms)
    assert len(played) - prefill >= 50 * msbc.PCM_BYTES - msbc.RATE * 2 * 20 // 1000


def test_cvsd_pacing_and_bounded_mic(tmp_path):
    br, phone, play, out = _bridge(8000, tmp_path)
    br._mic.push(b"\x01\x00" * 8000)           # 1 s of mic backlog → trimmed to 60 ms
    assert br._mic.trimmed > 0

    t = threading.Thread(target=br._io_loop_cvsd, daemon=True)
    t.start()
    time.sleep(0.1)
    for _ in range(20):
        phone.send(b"\x02\x00" * 30)           # 60-byte packets
        assert len(phone.recv(1024)) == 60
    _finish(br, play, out)
    t.join(timeout=2)
    played = (tmp_path / "play.raw").read_bytes()
    assert played.count(b"\x02\x00") >= 500
