"""
SCO audio bridge for HFP calls.

Audio path (direct, no pipe modules or loopbacks):

  Phone ─SCO─► recv ──► (mSBC decode) ──► pacat --playback ──► speaker
  mic ──► pacat --record ──► mic buffer ──► (mSBC encode) ──► send ──SCO─► Phone

How the SCO link is obtained, in order of preference:

  1. SCOListener accepts the link the phone (AG) opens after codec
     negotiation.  This is the normal HFP flow: the AG picks the codec with
     +BCS, then sets up eSCO with matching parameters.  The listener answers
     with the matching voice setting (transparent for mSBC, CVSD otherwise).
     Without a listener the phone's mSBC attempt is rejected and it falls back
     to narrowband CVSD.
  2. BlueZ MediaTransport1 (if something else owns the transport).
  3. Outbound SCO connect from our side (legacy fallback).

Timing: the SCO link is the clock.  One I/O thread receives a packet from the
phone, then sends exactly the same number of bytes back.  Microphone audio is
collected by a separate reader thread into a small bounded buffer, so delay
cannot build up on the TX side; playback writes are non-blocking into a small
pipe, so delay cannot build up on the RX side either.

CVSD (codec=1): kernel handles encode/decode; user space sees s16le 8 kHz.
mSBC (codec=2): transparent SCO; user space handles H2 framing + SBC at 16 kHz.

Python's socket module can't create/bind BTPROTO_SCO sockets reliably, so we
use libc via ctypes for socket(), bind(), listen(), accept() and connect().
"""
from __future__ import annotations

import ctypes as _ct
import fcntl
import logging
import os
import select
import socket
import struct as _struct
import subprocess
import threading
import time
from typing import Callable, Optional

logger = logging.getLogger(__name__)

_CVSD_RATE = 8000
_CVSD_MTU  = 48            # typical USB CVSD packet; only used as a fallback

_FORMAT   = "s16le"
_CHANNELS = 1

_RECV_SIZE        = 1024   # never truncate a SCO packet (SEQPACKET drops the rest)
_PLAYBACK_CHUNK_MS = 20    # batch decoded audio into ~20 ms writes to pacat
_PREFILL_MS        = 40    # silence written to pacat up front to absorb jitter
_MIC_MAX_MS        = 60    # mic backlog above this is trimmed (bounded latency)
_PIPE_SIZE         = 8192  # pacat stdin pipe: room for pacat's start-up prebuffer, still < 0.3 s
_F_SETPIPE_SZ      = 1031

# mSBC: the SBC frame always starts with these 3 bytes (sync + mSBC header)
_MSBC_SYNC = b"\xad\x00\x00"


def _pacat_supports_latency_flag() -> bool:
    """Return True if this pacat supports --latency-msec (not all Pi builds do)."""
    try:
        result = subprocess.run(
            ["pacat", "--help"], capture_output=True, text=True, timeout=3,
        )
        return "--latency-msec" in (result.stdout + result.stderr)
    except Exception:
        return False


_PACAT_LATENCY_FLAG: Optional[str] = None  # lazy-initialised


def _pacat_latency_arg() -> Optional[str]:
    global _PACAT_LATENCY_FLAG
    if _PACAT_LATENCY_FLAG is None:
        _PACAT_LATENCY_FLAG = "--latency-msec=40" if _pacat_supports_latency_flag() else ""
    return _PACAT_LATENCY_FLAG or None


class _MicBuffer:
    """Thread-safe bounded FIFO of mic PCM. Oldest audio is dropped on overflow."""

    def __init__(self, max_bytes: int):
        self._buf = bytearray()
        self._max = max_bytes
        self._lock = threading.Lock()
        self.trimmed = 0

    def push(self, data: bytes):
        with self._lock:
            self._buf += data
            excess = len(self._buf) - self._max
            if excess > 0:
                excess -= excess % 2          # keep sample alignment
                del self._buf[:excess]
                self.trimmed += excess

    def take(self, n: int) -> bytes:
        """Return exactly n bytes, padding with silence if not enough is buffered."""
        with self._lock:
            out = bytes(self._buf[:n])
            del self._buf[:n]
        if len(out) < n:
            out += b"\x00" * (n - len(out))
        return out


class SCOBridge:
    """
    Bridges a SCO socket to/from the user's speaker and mic via pacat.
    Call start() / start_with_fd(), then stop() when the call ends.
    """

    # Public names kept for compatibility with any code that checks them
    sink_name   = "hfp_spk"    # not used in this implementation
    source_name = "hfp_mic"

    def __init__(self):
        self._sco_sock: Optional[socket.socket] = None
        self._play_proc: Optional[subprocess.Popen] = None
        self._rec_proc:  Optional[subprocess.Popen] = None
        self._running = False
        self._threads: list[threading.Thread] = []
        self._lock = threading.RLock()
        self._gen = 0          # bumped per audio session; guards async stops
        self._dump = None
        self._rx_sizes: dict[int, int] = {}
        self._sco_mtu = 0
        # Echo cancellation: speakers + desk mic otherwise feed the far end's
        # own voice back to them, which their phone/network then suppresses
        # (choppy, robotic audio on our side too).
        self.echo_cancel = False
        self._ec_module: Optional[str] = None
        # Read-only facts about the current/last audio link, for Diagnostics.
        self._link: dict = {}
        self._play_state: Optional[dict] = None
        # Optional non-blocking listener on decoded remote audio
        # (e.g. a speech listener). Never blocks the SCO loop.
        self.rx_tap = None
        # Loudest sample heard / sent since the UI last looked (0..32767), for
        # the call screen's level meters. Read-only: measuring changes nothing.
        self._peak = {"rx": 0, "tx": 0}
        # Called as on_link_lost(why, seconds_running) when the phone side
        # closes the link unexpectedly (not on our own stop).
        self.on_link_lost = None
        self._started_at = 0.0
        # Set True when mSBC decode fails; subsequent calls use CVSD directly.
        # Cleared automatically when the app upgrades (new version may have fixed mSBC).
        from core.config import load_pref, save_pref
        from core.version import __version__
        self._msbc_failed: bool = load_pref("msbc_transparent_failed", False)
        if self._msbc_failed:
            flag_version = load_pref("msbc_transparent_failed_version", "0.0.0")
            if flag_version != __version__:
                self._msbc_failed = False
                save_pref("msbc_transparent_failed", False)
                logger.info(
                    "mSBC failure flag cleared after upgrade from %s → %s; "
                    "mSBC will be retried", flag_version, __version__,
                )

    @property
    def is_running(self) -> bool:
        return self._running

    # ── Entry points ──────────────────────────────────────────────────────────

    def start_with_fd(
        self, raw_fd: int, codec: int, output_sink: str = "", input_source: str = "",
    ) -> bool:
        """Start audio on an already-connected SCO fd (e.g. from SCOListener)."""
        with self._lock:
            self.stop()
            return self._start_audio(raw_fd, output_sink, input_source, codec)

    def start(
        self,
        device_path:   str,
        codec:         int,
        output_sink:   str = "",
        input_source:  str = "",
        bus            = None,
        adapter_addr:  str = "",
    ) -> bool:
        """
        Fallback path when the phone did not open SCO itself:
        tries MediaTransport1 first, then direct outbound SCO connect.
        Returns True if audio is running.
        """
        with self._lock:
            self.stop()

            remote_addr = _addr_from_device_path(device_path)
            if not remote_addr:
                logger.error("Cannot derive BT address from %s", device_path)
                return False
            self._remote_addr = remote_addr

            from bluetooth.at_handler import CODEC_MSBC
            want_msbc = (codec == CODEC_MSBC)

            if want_msbc and self._msbc_failed:
                logger.info(
                    "mSBC failed on a previous call — using CVSD 8kHz directly. "
                    "Set preferred_codec = 'cvsd' in config to make this permanent."
                )
                want_msbc = False
                codec = 1  # CVSD

            # Attempt 1 — BlueZ MediaTransport1 (codec handled by BlueZ)
            if bus is not None:
                fd = self._acquire_media_transport(device_path, bus)
                if fd >= 0:
                    return self._start_audio(fd, output_sink, input_source, codec)

            # Attempt 2 — direct SCO socket.
            if want_msbc:
                fd = self._connect_sco(
                    remote_addr, voice_setting=_BT_VOICE_TRANSPARENT,
                )
                if fd >= 0:
                    return self._start_audio(fd, output_sink, input_source, codec)
                logger.warning(
                    "Transparent SCO connect failed — falling back to CVSD."
                )
                codec = 1  # fall back to CVSD

            fd = self._connect_sco(remote_addr, voice_setting=_BT_VOICE_CVSD_16BIT)
            if fd >= 0:
                return self._start_audio(fd, output_sink, input_source, codec)

            logger.error("SCO bridge: could not establish link to %s", remote_addr)
            return False

    def link_info(self) -> dict:
        """Snapshot of the current (or last) audio link. Read-only."""
        info = dict(self._link)
        if not info:
            return {}
        info["running"] = self._running
        info["rx_packet_sizes"] = dict(sorted(self._rx_sizes.items()))
        ps = self._play_state or {}
        info["playback_dropped_bytes"] = ps.get("dropped", 0)
        return info

    def stop(self):
        self._running = False
        if self._link and self._link.get("ended") is None:
            self._link["ended"] = time.time()

        for proc in (self._play_proc, self._rec_proc):
            if proc:
                for stream in (proc.stdin, proc.stdout):
                    try:
                        if stream:
                            stream.close()
                    except Exception:
                        pass        # e.g. BrokenPipeError flushing to a dead pacat
                try:
                    proc.terminate()
                    proc.wait(timeout=2)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        self._play_proc = None
        self._rec_proc  = None
        self._teardown_echo_cancel()

        if self._sco_sock:
            try:
                self._sco_sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self._sco_sock.close()
            except OSError:
                pass
            self._sco_sock = None

        current = threading.current_thread()
        for t in self._threads:
            if t is not current:
                t.join(timeout=2)
        self._threads.clear()

    # ── SCO acquisition (fallbacks) ───────────────────────────────────────────

    def _acquire_media_transport(self, device_path: str, bus) -> int:
        """Return an fd from org.bluez.MediaTransport1, or -1."""
        HFP_HF_UUID = "0000111e-0000-1000-8000-00805f9b34fb"
        try:
            import dbus
            manager = dbus.Interface(
                bus.get_object("org.bluez", "/"),
                "org.freedesktop.DBus.ObjectManager",
            )
            for path, ifaces in manager.GetManagedObjects().items():
                if "org.bluez.MediaTransport1" not in ifaces:
                    continue
                props = ifaces["org.bluez.MediaTransport1"]
                if (str(props.get("Device", "")) == device_path and
                        HFP_HF_UUID in str(props.get("UUID", "")).lower()):
                    transport = dbus.Interface(
                        bus.get_object("org.bluez", path),
                        "org.bluez.MediaTransport1",
                    )
                    fd_obj, _, _ = transport.Acquire()
                    raw_fd = fd_obj.take()
                    logger.info("Acquired MediaTransport1 fd=%d", raw_fd)
                    return raw_fd
        except Exception as e:
            logger.debug("MediaTransport1 not available: %s", e)
        return -1

    def _connect_sco(
        self,
        remote_addr: str,
        attempts: int = 8,
        voice_setting: Optional[int] = None,
        retry_delay: float = 0.4,
    ) -> int:
        """
        Try to connect a BTPROTO_SCO socket to remote_addr.
        Retries up to `attempts` times (phone may take a moment to open SCO).
        Returns the fd, or -1.
        """
        if voice_setting is None:
            voice_setting = _BT_VOICE_CVSD_16BIT
        for i in range(attempts):
            fd = _sco_connect(remote_addr, timeout_sec=1.0, voice_setting=voice_setting)
            if fd >= 0:
                logger.info("SCO connected to %s (attempt %d)", remote_addr, i + 1)
                return fd
            if i < attempts - 1:
                threading.Event().wait(retry_delay)
        logger.warning("SCO connect failed after %d attempts to %s", attempts, remote_addr)
        return -1

    # ── Audio forwarding ──────────────────────────────────────────────────────

    def _start_audio(
        self, raw_fd: int, output_sink: str, input_source: str, codec: int,
    ) -> bool:
        from audio import msbc as _msbc
        from bluetooth.at_handler import CODEC_MSBC
        use_msbc = (codec == CODEC_MSBC)
        import time as _time
        self._started_at = _time.monotonic()

        if use_msbc and not _msbc.AVAILABLE:
            logger.warning(
                "mSBC negotiated but libsbc not installed — audio will be garbled. "
                "Install with: sudo apt-get install libsbc1"
            )
            use_msbc = False

        try:
            self._sco_sock = socket.fromfd(
                raw_fd, socket.AF_BLUETOOTH,
                socket.SOCK_SEQPACKET, socket.BTPROTO_SCO,
            )
            os.close(raw_fd)
        except Exception as e:
            logger.error("SCO socket wrap failed: %s", e)
            try:
                os.close(raw_fd)
            except OSError:
                pass
            return False

        self._output_sink  = output_sink
        self._input_source = input_source
        self._sco_mtu = _sco_socket_mtu(self._sco_sock)

        rx_codec = tx_codec = None
        if use_msbc:
            try:
                rx_codec = _msbc.MSBCCodec()
                tx_codec = _msbc.MSBCCodec()
            except Exception as e:
                logger.error("mSBC codec init failed (%s) — falling back to CVSD", e)
                if rx_codec:
                    rx_codec.close()
                rx_codec = tx_codec = None
                use_msbc = False

        rate = _msbc.RATE if use_msbc else _CVSD_RATE
        self._rate = rate
        latency_arg = _pacat_latency_arg()
        output_sink, input_source = self._setup_echo_cancel(output_sink, input_source, rate)
        self._link = {
            "codec": "mSBC" if use_msbc else "CVSD",
            "sample_rate": rate,
            "sco_mtu": self._sco_mtu,
            "echo_cancel": self._ec_module is not None,
            "output": self._output_sink or "(default)",
            "input": self._input_source or "(default)",
            "started": time.time(),
            "ended": None,
        }

        play_cmd = [
            "pacat", "--playback", "--raw",
            f"--format={_FORMAT}", f"--rate={rate}", f"--channels={_CHANNELS}",
        ]
        if latency_arg:
            play_cmd.append(latency_arg)
        if output_sink:
            play_cmd.append(f"--device={output_sink}")

        rec_cmd = [
            "pacat", "--record", "--raw",
            f"--format={_FORMAT}", f"--rate={rate}", f"--channels={_CHANNELS}",
        ]
        if latency_arg:
            rec_cmd.append(latency_arg)
        if input_source:
            rec_cmd.append(f"--device={input_source}")

        try:
            self._play_proc = subprocess.Popen(
                play_cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL,
            )
            self._rec_proc = subprocess.Popen(
                rec_cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            )
        except Exception as e:
            logger.error("Failed to start pacat: %s", e)
            for c in (rx_codec, tx_codec):
                if c:
                    c.close()
            return False

        _shrink_playback_pipe(self._play_proc)
        self._wait_playback_ready()

        codec_name = "mSBC 16kHz" if use_msbc else "CVSD 8kHz"
        logger.info("SCO audio: %s  mtu=%s  out=%s  in=%s",
                    codec_name, self._sco_mtu or "?",
                    output_sink or "(default)", input_source or "(default)")

        self._gen += 1
        self._open_dump(codec_name, rate)
        bytes_per_ms = rate * 2 // 1000
        self._mic = _MicBuffer(_MIC_MAX_MS * bytes_per_ms)
        self._running = True

        t_mic = threading.Thread(target=self._mic_loop, name="SCO-MIC", daemon=True)
        if use_msbc:
            t_io = threading.Thread(
                target=self._io_loop_msbc, args=(rx_codec, tx_codec),
                name="SCO-IO", daemon=True,
            )
        else:
            t_io = threading.Thread(target=self._io_loop_cvsd, name="SCO-IO", daemon=True)

        t_mic.start()
        t_io.start()
        self._threads = [t_io, t_mic]
        return True

    # ── Echo cancellation (PipeWire module-echo-cancel, WebRTC) ──────────────

    _EC_SINK   = "handsfree_ec_sink"
    _EC_SOURCE = "handsfree_ec_source"

    def _setup_echo_cancel(self, output_sink: str, input_source: str, rate: int):
        """Load the echo canceller between the real speaker/mic and pacat.
        Returns the (sink, source) pacat should use."""
        if not self.echo_cancel:
            return output_sink, input_source
        _unload_stale_echo_cancel()
        sink = output_sink or _pactl_default("sink")
        src = input_source or _pactl_default("source")
        if not sink or not src:
            logger.warning("Echo cancel: no default sink/source — skipping")
            return output_sink, input_source
        cmd = [
            "pactl", "load-module", "module-echo-cancel", "aec_method=webrtc",
            f"source_name={self._EC_SOURCE}", f"sink_name={self._EC_SINK}",
            f"source_master={src}", f"sink_master={sink}",
            f"rate={rate}", "channels=1",
        ]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        except Exception as e:
            logger.warning("Echo cancel unavailable (%s) — mic will pick up speakers", e)
            return output_sink, input_source
        if r.returncode != 0 or not r.stdout.strip():
            logger.warning("Echo cancel failed to load: %s", (r.stderr or "").strip())
            return output_sink, input_source
        self._ec_module = r.stdout.strip()
        logger.info("Echo cancel on (webrtc)  speaker=%s  mic=%s", sink, src)
        return self._EC_SINK, self._EC_SOURCE

    def _teardown_echo_cancel(self):
        mod, self._ec_module = self._ec_module, None
        if mod:
            try:
                subprocess.run(["pactl", "unload-module", mod],
                               capture_output=True, timeout=5)
            except Exception:
                pass

    # ── Diagnostics: HANDSFREE_AUDIO_DUMP=1 saves each call's audio ──────────

    def _open_dump(self, codec_name: str, rate: int):
        self._dump = None
        self._rx_sizes: dict[int, int] = {}
        if not os.environ.get("HANDSFREE_AUDIO_DUMP"):
            return
        import time as _time
        d = os.path.expanduser(
            f"~/.cache/omnihook/dump/{_time.strftime('%Y%m%d-%H%M%S')}")
        try:
            os.makedirs(d, exist_ok=True)
            self._dump = {k: open(os.path.join(d, k), "wb")
                          for k in ("rx_air.bin", "rx_pcm.raw", "tx_pcm.raw", "tx_air.bin")}
            with open(os.path.join(d, "info.txt"), "w") as fh:
                fh.write(f"codec={codec_name}\nrate={rate}\nformat=s16le mono\n"
                         f"mtu={self._sco_mtu}\n")
            logger.info("Audio dump enabled: %s", d)
        except OSError as e:
            logger.warning("Audio dump disabled: %s", e)
            self._dump = None

    def _measure(self, which: str, pcm: bytes):
        """Remember the loudest sample (s16le) for the level meters (a few
        hundred samples per 20 ms; cheap). Never raises into the audio loop."""
        try:
            n = len(pcm) - len(pcm) % 2
            if n:
                s = memoryview(pcm)[:n].cast("h")
                peak = max(max(s), -min(s))
                if peak > self._peak[which]:
                    self._peak[which] = peak
        except Exception:
            pass

    def take_levels(self) -> tuple[int, int]:
        """(phone → speaker, mic → phone) loudest samples since the last call,
        then start over. 0 when no audio is flowing."""
        rx, tx = self._peak["rx"], self._peak["tx"]
        self._peak["rx"] = self._peak["tx"] = 0
        return (rx, tx) if self._running else (0, 0)

    def _d(self, name: str, data: bytes):
        if self._dump:
            try:
                self._dump[name].write(data)
            except Exception:
                pass

    def _close_dump(self):
        if self._rx_sizes:
            logger.info("SCO RX packet sizes: %s",
                        dict(sorted(self._rx_sizes.items())))
        if getattr(self, "_dump", None):
            for f in self._dump.values():
                try:
                    f.close()
                except Exception:
                    pass
            self._dump = None

    # ── Shared helpers for the I/O loops ──────────────────────────────────────

    def _wait_playback_ready(self, timeout: float = 2.0):
        """Block until pacat is actually consuming its stdin.

        pacat needs a moment to connect (longer through the echo canceller).
        If the SCO loop starts writing before then, the small pipe fills and
        audio gets dropped — audible as static at the start of the call.
        """
        import time as _time
        proc = self._play_proc
        try:
            fd = proc.stdin.fileno()
            if not isinstance(fd, int):
                return
            probe = b"\x00" * 512
            os.write(fd, probe)
            t0 = _time.monotonic()
            while _time.monotonic() - t0 < timeout:
                if _pipe_fill(fd) == 0:
                    logger.debug("Playback ready after %.0f ms",
                                 (_time.monotonic() - t0) * 1000)
                    return
                if proc.poll() is not None:
                    return
                _time.sleep(0.01)
            logger.warning("Playback stream slow to start (> %.1fs)", timeout)
        except Exception:
            pass

    def _mic_loop(self):
        """pacat record stdout → bounded mic buffer."""
        proc = self._rec_proc
        mic = self._mic
        chunk = max(2, self._rate * 2 // 100)   # 10 ms reads
        try:
            while self._running and proc:
                data = proc.stdout.read1(chunk) if hasattr(proc.stdout, "read1") \
                    else proc.stdout.read(chunk)
                if not data:
                    break
                mic.push(data)
        except (OSError, ValueError):
            pass
        logger.debug("SCO-MIC loop ended (trimmed %d bytes of mic backlog)", mic.trimmed)

    def _drain_stale_rx(self, sock):
        """Discard audio the kernel queued before we started reading."""
        dropped = 0
        try:
            sock.setblocking(False)
            while True:
                data = sock.recv(_RECV_SIZE)
                if not data:
                    break
                dropped += len(data)
        except (BlockingIOError, InterruptedError):
            pass
        except OSError:
            pass
        finally:
            try:
                sock.settimeout(0.5)
            except OSError:
                pass
        if dropped:
            logger.debug("SCO: dropped %d bytes of stale queued audio", dropped)

    def _recv(self, sock) -> Optional[bytes]:
        """Receive one SCO packet. Returns b'' on timeout, None on close/error."""
        try:
            data = sock.recv(_RECV_SIZE)
        except socket.timeout:
            return b""
        except OSError:
            return None
        if data:
            self._rx_sizes[len(data)] = self._rx_sizes.get(len(data), 0) + 1
            self._d("rx_air.bin", data)
        return data if data else None

    def _send(self, sock, data: bytes) -> bool:
        self._d("tx_air.bin", data)
        try:
            sock.send(data)
            return True
        except (BlockingIOError, socket.timeout):
            return True          # controller busy — drop this packet
        except OSError:
            return False

    def _playback_writer(self):
        """Return (write, flush) closures doing batched, non-blocking pacat writes."""
        proc = self._play_proc
        batch = bytearray()
        threshold = self._rate * 2 * _PLAYBACK_CHUNK_MS // 1000
        state = {"dropped": 0, "dead": False}
        self._play_state = state
        try:
            fd = proc.stdin.fileno()
            if not isinstance(fd, int):
                fd = -1
        except Exception:
            fd = -1

        import time as _time
        t_start = _time.monotonic()
        drop_times: list = []
        state["drop_times"] = drop_times

        def _emit(data: bytes):
            # Write straight to the pipe fd.  Python's buffered writer keeps
            # leftovers after a partial non-blocking write and later emits
            # them split mid-sample, which turns into loud static.  Raw writes
            # of <= PIPE_BUF bytes are atomic: all or nothing.
            try:
                if fd >= 0:
                    for i in range(0, len(data), 4096):
                        part = data[i:i + 4096]
                        try:
                            os.write(fd, part)
                        except BlockingIOError:
                            state["dropped"] += len(part)  # sink behind — drop
                            if len(drop_times) < 20:
                                drop_times.append(round(_time.monotonic() - t_start, 2))
                else:
                    proc.stdin.write(data)
                    proc.stdin.flush()
            except (BrokenPipeError, ValueError, OSError):
                state["dead"] = True

        def write(pcm: bytes) -> bool:
            self._d("rx_pcm.raw", pcm)
            self._measure("rx", pcm)
            tap = self.rx_tap
            if tap is not None:
                try:
                    tap(pcm)
                except Exception:
                    self.rx_tap = None          # never let a listener hurt the call
            batch.extend(pcm)
            if len(batch) >= threshold:
                _emit(bytes(batch))
                batch.clear()
            return not state["dead"]

        _emit(b"\x00" * (self._rate * 2 * _PREFILL_MS // 1000))
        return write, state

    def _stop_if_current(self, gen: int):
        """Stop only if no newer audio session has started in the meantime."""
        with self._lock:
            if gen == self._gen:
                self.stop()

    def _on_link_closed(self, why: str):
        if not self._running:
            return              # we are stopping on purpose (hang-up) — not an error
        import time as _time
        ran = _time.monotonic() - self._started_at if self._started_at else 0.0
        logger.info("SCO link closed (%s) after %.1f s", why, ran)
        if self._running:
            # Phone dropped SCO (e.g. audio moved to handset). Release pacat
            # so the next accepted link can start cleanly.
            gen = self._gen

            def stop_then_report():
                self._stop_if_current(gen)
                cb = self.on_link_lost
                if cb is not None:
                    try:
                        cb(why, ran)
                    except Exception:
                        logger.exception("on_link_lost handler failed")

            threading.Thread(target=stop_then_report, daemon=True, name="SCO-Stop").start()

    # ── CVSD (8 kHz, kernel handles codec) ────────────────────────────────────

    def _io_loop_cvsd(self):
        """Phone → speaker, and for every packet received send one mic packet back."""
        sock = self._sco_sock
        if sock is None:
            return
        self._drain_stale_rx(sock)
        write, state = self._playback_writer()
        mtu = self._sco_mtu or 0
        why = "stopped"
        while self._running:
            data = self._recv(sock)
            if data is None:
                why = "remote closed"
                break
            if not data:
                continue
            if not write(data):
                why = "playback died"
                break
            n = len(data)
            if mtu and n > mtu:
                n = mtu
            n -= n % 2
            if n:
                mic_pcm = self._mic.take(n)
                self._d("tx_pcm.raw", mic_pcm)
                self._measure("tx", mic_pcm)
            if n and not self._send(sock, mic_pcm):
                why = "send failed"
                break
        if state["dropped"]:
            logger.info("SCO-IO: dropped %d bytes of playback (sink behind) at t=%s s",
                        state["dropped"], state.get("drop_times"))
        self._close_dump()
        logger.debug("SCO-IO-CVSD loop ended")
        if why != "stopped":
            self._on_link_closed(why)

    # ── mSBC (16 kHz, user-space SBC + H2 framing) ────────────────────────────

    def _io_loop_msbc(self, rx_codec, tx_codec):
        from audio.msbc import FRAME_LEN, PCM_BYTES
        sock = self._sco_sock
        if sock is None:
            rx_codec.close()
            tx_codec.close()
            return
        self._drain_stale_rx(sock)
        write, state = self._playback_writer()
        mtu = self._sco_mtu or 0

        rx_buf = bytearray()
        tx_buf = bytearray()
        decoded_any = False
        garbage = 0           # bytes received without finding a valid frame
        why = "stopped"
        try:
            while self._running:
                data = self._recv(sock)
                if data is None:
                    why = "remote closed"
                    break
                if not data:
                    continue

                # ── RX: reassemble SBC frames from the byte stream ────────────
                # Adapters deliver transparent SCO in arbitrary packet sizes
                # (e.g. 24/48/72 bytes over USB), so frames straddle packets.
                rx_buf += data
                while True:
                    p = rx_buf.find(_MSBC_SYNC)
                    if p < 0:
                        keep = len(_MSBC_SYNC) - 1
                        garbage += max(0, len(rx_buf) - keep)
                        del rx_buf[:max(0, len(rx_buf) - keep)]
                        break
                    if len(rx_buf) < p + FRAME_LEN:
                        garbage += p
                        del rx_buf[:p]
                        break
                    pcm = rx_codec.decode(bytes(rx_buf[p:p + FRAME_LEN]))
                    if pcm:
                        decoded_any = True
                        garbage = 0
                        del rx_buf[:p + FRAME_LEN]
                        if not write(pcm):
                            why = "playback died"
                            break
                    else:
                        # false sync match — skip past it and keep searching
                        garbage += p + 1
                        del rx_buf[:p + 1]
                if why == "playback died":
                    break

                if not decoded_any and garbage > 32000:   # ~2 s of air time
                    logger.warning(
                        "mSBC RX: no valid frames in %d bytes (first byte 0x%02x) — "
                        "adapter may not support transparent SCO", garbage, data[0],
                    )
                    threading.Thread(
                        target=self._switch_to_cvsd_fallback, args=(self._gen,),
                        daemon=True, name="SCO-CVSD-Fallback",
                    ).start()
                    why = "stopped"
                    break

                # ── TX: send as many bytes as we just received ────────────────
                n = len(data)
                if mtu and n > mtu:
                    n = mtu
                while len(tx_buf) < n:
                    mic_pcm = self._mic.take(PCM_BYTES)
                    self._d("tx_pcm.raw", mic_pcm)
                    self._measure("tx", mic_pcm)
                    tx_buf += tx_codec.encode(mic_pcm)
                if not self._send(sock, bytes(tx_buf[:n])):
                    why = "send failed"
                    break
                del tx_buf[:n]
        finally:
            rx_codec.close()
            tx_codec.close()
        if state["dropped"]:
            logger.info("SCO-IO: dropped %d bytes of playback (sink behind) at t=%s s",
                        state["dropped"], state.get("drop_times"))
        self._close_dump()
        logger.debug("SCO-IO-mSBC loop ended")
        if why != "stopped":
            self._on_link_closed(why)

    # ── CVSD auto-fallback ────────────────────────────────────────────────────

    def _switch_to_cvsd_fallback(self, gen: Optional[int] = None):
        """
        Called when mSBC decode fails consistently.

        The phone will not re-route audio to a new CVSD link mid-call, so we
        mark _msbc_failed so the NEXT call negotiates CVSD from the start,
        and stop audio for this call (the user can hang up normally).
        """
        self._msbc_failed = True
        from core.config import save_pref
        from core.version import __version__
        save_pref("msbc_transparent_failed", True)
        save_pref("msbc_transparent_failed_version", __version__)
        logger.warning(
            "mSBC audio failed — adapter does not deliver valid mSBC frames in "
            "transparent SCO mode. Audio is unavailable for this call. "
            "Hang up and redial; the next call will use CVSD (8 kHz) automatically. "
            "For a permanent fix: set preferred_codec = 'cvsd' in your config file."
        )
        self._stop_if_current(self._gen if gen is None else gen)


class SCOListener:
    """
    Listens for the SCO link the phone (AG) opens and accepts it with the
    voice setting that matches the negotiated codec.

    Uses BT_DEFER_SETUP so we can set BT_VOICE on the accepted socket before
    the kernel answers the controller's connection request.
    """

    def __init__(
        self,
        on_accept: Callable[[int, int], None],
        get_codec: Callable[[], int],
    ):
        self._on_accept = on_accept
        self._get_codec = get_codec
        self._fd = -1
        self._remote = ""
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self, adapter_addr: str, remote_addr: str) -> bool:
        self.stop()
        self._remote = remote_addr.upper()
        fd = _sco_listen(adapter_addr)
        if fd < 0:
            logger.warning("SCO listener could not be opened — phone-initiated "
                           "audio links will be rejected (wideband unavailable)")
            return False
        self._fd = fd
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="SCO-Listen", daemon=True)
        self._thread.start()
        logger.info("SCO listener ready on %s for %s",
                    adapter_addr or "any adapter", self._remote)
        return True

    def stop(self):
        self._stop.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)
        self._thread = None
        if self._fd >= 0:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = -1

    def _loop(self):
        libc = _load_libc()
        while not self._stop.is_set():
            try:
                r, _, _ = select.select([self._fd], [], [], 0.5)
            except (OSError, ValueError):
                break
            if not r:
                continue
            peer = _sockaddr_sco()
            plen = _ct.c_uint32(_ct.sizeof(peer))
            cfd = libc.accept(self._fd, _ct.byref(peer), _ct.byref(plen))
            if cfd < 0:
                logger.debug("SCO accept failed errno=%d", _ct.get_errno())
                continue
            addr = _bdaddr_to_mac(peer.sco_bdaddr)
            if self._remote and addr != self._remote:
                logger.info("SCO from unexpected device %s — rejecting", addr)
                libc.close(cfd)
                continue

            from bluetooth.at_handler import CODEC_MSBC
            codec = self._get_codec()
            voice = _BT_VOICE_TRANSPARENT if codec == CODEC_MSBC else _BT_VOICE_CVSD_16BIT
            vs = _struct.pack("@H", voice)
            vs_buf = (_ct.c_char * len(vs))(*vs)
            if libc.setsockopt(cfd, _SOL_BLUETOOTH, _BT_VOICE, vs_buf, len(vs)) < 0:
                logger.warning("SCO accept: BT_VOICE 0x%04x failed errno=%d",
                               voice, _ct.get_errno())
            # With deferred setup, a read() authorises the pending connection.
            one = _ct.create_string_buffer(1)
            if libc.read(cfd, one, 1) < 0:
                logger.warning("SCO accept: authorisation failed errno=%d", _ct.get_errno())
                libc.close(cfd)
                continue
            logger.info("SCO link accepted from %s (%s)", addr,
                        "mSBC/transparent" if codec == CODEC_MSBC else "CVSD")
            try:
                self._on_accept(cfd, codec)
            except Exception as e:
                logger.error("SCO accept handler failed: %s", e, exc_info=True)
                try:
                    os.close(cfd)
                except OSError:
                    pass
        logger.debug("SCO listener stopped")


# ── Helpers ───────────────────────────────────────────────────────────────────

def _addr_from_device_path(device_path: str) -> str:
    try:
        dev_part = device_path.split("/")[-1]
        if dev_part.startswith("dev_"):
            return dev_part[4:].replace("_", ":")
    except Exception:
        pass
    return ""


def _pipe_fill(fd: int) -> int:
    """Bytes currently queued in a pipe (FIONREAD works on either end)."""
    import termios
    buf = _struct.pack("@i", 0)
    return _struct.unpack("@i", fcntl.ioctl(fd, termios.FIONREAD, buf))[0]


def _pactl_default(kind: str) -> str:
    try:
        r = subprocess.run(["pactl", f"get-default-{kind}"],
                           capture_output=True, text=True, timeout=3)
        return r.stdout.strip()
    except Exception:
        return ""


def _unload_stale_echo_cancel():
    """Remove an echo canceller left behind by a crashed previous run."""
    try:
        out = subprocess.run(["pactl", "list", "short", "modules"],
                             capture_output=True, text=True, timeout=3).stdout
        for line in out.splitlines():
            if "module-echo-cancel" in line and SCOBridge._EC_SINK in line:
                subprocess.run(["pactl", "unload-module", line.split()[0]],
                               capture_output=True, timeout=5)
    except Exception:
        pass


def _shrink_playback_pipe(proc):
    """Keep at most a few KiB queued for pacat and never block the SCO thread."""
    try:
        fd = proc.stdin.fileno()
        if not isinstance(fd, int):
            return
        try:
            fcntl.fcntl(fd, _F_SETPIPE_SZ, _PIPE_SIZE)
        except OSError:
            pass
        os.set_blocking(fd, False)
    except Exception:
        pass


def sco_fd_alive(fd: int) -> bool:
    """False if a connected SCO fd has already been closed by the phone/controller.

    Uses only the kernel's hang-up/error flags (no read, no blocking). Socket
    options are NOT a usable signal: right after the phone opens a link they
    can be unavailable on a perfectly good link (logged as mtu=?).
    """
    if fd < 0:
        return False
    try:
        p = select.poll()
        bad = select.POLLERR | select.POLLHUP | select.POLLNVAL | getattr(select, "POLLRDHUP", 0)
        p.register(fd, select.POLLIN | bad)
        for _fd, ev in p.poll(0):
            if ev & bad:
                return False
    except (OSError, ValueError):
        return False
    return True


def _sco_socket_mtu(sock) -> int:
    """Read the SCO MTU (struct sco_options) from the socket, or 0 if unknown."""
    try:
        raw = sock.getsockopt(_SOL_SCO, _SCO_OPTIONS, 2)
        if isinstance(raw, (bytes, bytearray)) and len(raw) >= 2:
            return _struct.unpack("@H", raw[:2])[0]
    except Exception:
        pass
    return 0


# ── ctypes SCO socket (Python's socket module is unreliable for BTPROTO_SCO) ──

_AF_BLUETOOTH   = 31
_SOCK_SEQPACKET =  5
_BTPROTO_SCO    =  2
_SOL_SOCKET     =  1
_SO_SNDTIMEO    = 13
_SOL_SCO        = 17
_SCO_OPTIONS    =  1
_SOL_BLUETOOTH  = 274
_BT_DEFER_SETUP =  7
_BT_VOICE       = 11
# Voice settings: kernel passes raw bytes (mSBC) vs. converts CVSD↔PCM
_BT_VOICE_TRANSPARENT = 0x0003
_BT_VOICE_CVSD_16BIT  = 0x0060


class _sockaddr_sco(_ct.Structure):
    _fields_ = [
        ("sco_family", _ct.c_uint16),
        ("sco_bdaddr", _ct.c_uint8 * 6),
    ]


def _mac_to_bdaddr(mac: str):
    octets = [int(x, 16) for x in mac.split(":")]
    octets.reverse()   # bdaddr is little-endian
    return (_ct.c_uint8 * 6)(*octets)


def _bdaddr_to_mac(bdaddr) -> str:
    return ":".join(f"{b:02X}" for b in reversed(list(bdaddr)))


def _load_libc():
    """Load libc via ctypes, works on x86-64, ARM (Pi), aarch64, etc."""
    from ctypes.util import find_library
    name = find_library("c") or "libc.so.6"
    return _ct.CDLL(name, use_errno=True)


def _sco_listen(adapter_addr: str = "") -> int:
    """
    Open a deferred-setup listening SCO socket.  Binding to the adapter's own
    address (rather than BDADDR_ANY) makes the kernel prefer this listener over
    any wildcard SCO listener another process may hold.
    Returns the fd, or -1.
    """
    try:
        libc = _load_libc()
        fd = libc.socket(_AF_BLUETOOTH, _SOCK_SEQPACKET, _BTPROTO_SCO)
        if fd < 0:
            return -1

        bound = False
        for addr in ([adapter_addr] if adapter_addr else []) + ["00:00:00:00:00:00"]:
            local = _sockaddr_sco(_AF_BLUETOOTH, _mac_to_bdaddr(addr))
            if libc.bind(fd, _ct.byref(local), _ct.sizeof(local)) == 0:
                bound = True
                break
            logger.debug("SCO listen bind(%s) failed errno=%d", addr, _ct.get_errno())
        if not bound:
            libc.close(fd)
            return -1

        # Must be set after bind() (kernel requires BT_BOUND/BT_LISTEN state).
        # Without it the kernel accepts the link before we can choose the
        # voice setting, so mSBC links get set up with the CVSD default.
        one = _struct.pack("@I", 1)
        one_buf = (_ct.c_char * len(one))(*one)
        if libc.setsockopt(fd, _SOL_BLUETOOTH, _BT_DEFER_SETUP, one_buf, len(one)) < 0:
            logger.warning("BT_DEFER_SETUP failed errno=%d — codec-matched accept "
                           "unavailable", _ct.get_errno())

        if libc.listen(fd, 1) < 0:
            logger.debug("SCO listen failed errno=%d", _ct.get_errno())
            libc.close(fd)
            return -1
        return fd
    except Exception as e:
        logger.debug("_sco_listen exception: %s", e)
        return -1


def _sco_connect(
    remote_mac: str,
    timeout_sec: float = 2.0,
    voice_setting: int = _BT_VOICE_CVSD_16BIT,
) -> int:
    """
    Open and connect a BTPROTO_SCO socket via libc.
    Returns raw fd on success, -1 on failure.

    voice_setting controls what the kernel does with the SCO data:
      _BT_VOICE_CVSD_16BIT  (0x0060) — kernel converts CVSD↔16-bit PCM (CVSD calls)
      _BT_VOICE_TRANSPARENT (0x0003) — kernel passes raw bytes through (mSBC calls)
    """
    try:
        libc = _load_libc()

        fd = libc.socket(_AF_BLUETOOTH, _SOCK_SEQPACKET, _BTPROTO_SCO)
        if fd < 0:
            return -1

        vs = _struct.pack("@H", voice_setting)  # uint16_t, native byte order
        vs_buf = (_ct.c_char * len(vs))(*vs)
        if libc.setsockopt(fd, _SOL_BLUETOOTH, _BT_VOICE, vs_buf, len(vs)) < 0:
            err = _ct.get_errno()
            libc.close(fd)
            logger.debug(
                "BT_VOICE setsockopt failed (voice=0x%04x, errno=%d) — "
                "adapter may not support this mode", voice_setting, err,
            )
            return -1

        local = _sockaddr_sco(_AF_BLUETOOTH, _mac_to_bdaddr("00:00:00:00:00:00"))
        if libc.bind(fd, _ct.byref(local), _ct.sizeof(local)) < 0:
            libc.close(fd)
            return -1

        tv = _struct.pack("@ll", int(timeout_sec), 0)
        tv_buf = (_ct.c_char * len(tv))(*tv)
        libc.setsockopt(fd, _SOL_SOCKET, _SO_SNDTIMEO, tv_buf, len(tv))

        remote = _sockaddr_sco(_AF_BLUETOOTH, _mac_to_bdaddr(remote_mac))
        if libc.connect(fd, _ct.byref(remote), _ct.sizeof(remote)) < 0:
            libc.close(fd)
            return -1

        return fd
    except Exception as e:
        logger.debug("_sco_connect exception: %s", e)
        return -1
