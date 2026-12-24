"""
Audio routing manager — routes HFP call audio to/from the user's chosen headset.

Audio flow during a call (direct pacat path, no pipe modules or loopbacks):
  Phone (SCO) → SCOBridge._rx_loop → pacat --playback → output_sink (speaker)
  input_source (mic) → pacat --record → SCOBridge._tx_loop → Phone (SCO)

If no specific call device is configured, pacat uses the system default.

SCO link: while a phone is connected we keep a SCOListener open so the phone
can open the audio link itself right after +BCS codec selection (required for
mSBC wideband).  If the phone has not opened it by the time the call is
active, we fall back to connecting it ourselves.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import threading
from typing import Optional

from audio.sco_bridge import SCOBridge, SCOListener, _addr_from_device_path, sco_fd_alive

logger = logging.getLogger(__name__)


class AudioManager:

    CODEC_CVSD = 1
    CODEC_MSBC = 2

    def __init__(self):
        self._active = False
        self._bridge = SCOBridge()

        # Device names (pactl short names); "" = system default
        self._call_output_sink:   str = ""
        self._call_input_source:  str = ""
        self._call_volume:        int = 80   # 0-100
        # The speaker volume from before the call, put back when it ends
        self._volume_before: Optional[tuple[str, int]] = None

        # Supplied by HandsFreeApp when a phone connects
        self._device_path:  str = ""
        self._adapter_addr: str = ""
        self._dbus_bus = None

        # Codec most recently selected by the phone via +BCS
        self._codec: int = self.CODEC_CVSD
        self._transport: str = ""
        # Phone-initiated SCO link accepted before the call went active
        self._lock = threading.Lock()
        self._pending_fd: int = -1
        self._pending_codec: int = self.CODEC_CVSD
        self._pending_evt = threading.Event()
        self._call_wanted = False
        self._listener = SCOListener(self._on_sco_accepted, lambda: self._codec)
        # Recovery when a link dies right at the start of a call (see _on_link_lost)
        self._bridge.on_link_lost = self._on_link_lost
        self._recovered = False
        self._accept_count = 0
        self._call_codec: int = self.CODEC_CVSD

    # ── Configuration (called by HandsFreeApp) ────────────────────────────────

    def set_call_context(self, device_path: str, adapter_addr: str, bus):
        self._device_path  = device_path
        self._adapter_addr = adapter_addr
        self._dbus_bus     = bus
        remote = _addr_from_device_path(device_path)
        if remote:
            self._listener.start(adapter_addr, remote)

    def clear_call_context(self):
        """Phone disconnected — stop listening and release any audio link."""
        self._listener.stop()
        self.on_call_ended()
        self._drop_pending()

    def set_codec(self, codec: int):
        """Record the codec chosen by the phone (+BCS). Called from the SLC thread."""
        self._codec = codec
        self._codec_picks = getattr(self, "_codec_picks", 0) + 1

    # ── Phone-initiated SCO ───────────────────────────────────────────────────

    def _on_sco_accepted(self, fd: int, codec: int):
        with self._lock:
            self._accept_count += 1
            if self._call_wanted:
                start_now = True
            else:
                # Call not active yet (e.g. phone opened audio while alerting).
                # Hold the link; on_call_started will use it.
                # (Also seen when the phone plays something as call audio with
                # no call at all, such as voicemail: logged to tell the two apart.)
                logger.info("Phone opened call audio while no call is active "
                            "(codec %d); holding it for a call", codec)
                self._close_pending_locked()
                self._pending_fd, self._pending_codec = fd, codec
                self._pending_evt.set()
                start_now = False
        if start_now:
            # Mid-call (re)open, e.g. audio moved back from the handset or the
            # phone switched codec. Replace whatever was running.
            self._start_fd(fd, codec)

    def _take_pending(self) -> tuple[int, int]:
        with self._lock:
            fd, codec = self._pending_fd, self._pending_codec
            self._pending_fd = -1
            self._pending_evt.clear()
            return fd, codec

    def _close_pending_locked(self):
        if self._pending_fd >= 0:
            try:
                os.close(self._pending_fd)
            except OSError:
                pass
        self._pending_fd = -1
        self._pending_evt.clear()

    def _drop_pending(self):
        with self._lock:
            self._close_pending_locked()

    def _start_fd(self, fd: int, codec: int) -> bool:
        ok = self._bridge.start_with_fd(
            fd, codec, self._call_output_sink, self._call_input_source,
        )
        if ok:
            self._active = True
            self._transport = "phone-initiated SCO"
            self._apply_volume()
        return ok

    def link_info(self) -> dict:
        """Read-only snapshot of the current/last call audio link (Diagnostics)."""
        info = self._bridge.link_info()
        if info:
            info["transport"] = self._transport
        return info

    SPEAKER_METER_FLOOR_DB = -60.0
    MIC_METER_FLOOR_DB = -40.0

    def take_levels(self) -> tuple[float, float]:
        """Call audio levels for the meters, 0..1 on a decibel scale up to full:
        (what the phone sends to the speaker, what the mic sends). The mic
        scale starts at −40 dB, not −60: echo cancellation leaves a faint trace
        of the other side's voice, and it shouldn't look like you talking."""
        import math
        import time as _time
        # Several meters (call screen, compact window) may ask in the same
        # tick: give them all the same reading.
        now = _time.monotonic()
        cached = getattr(self, "_levels_cache", None)
        if cached and now - cached[0] < 0.04:
            return cached[1]
        try:
            rx, tx = self._bridge.take_levels()
        except Exception:
            return 0.0, 0.0

        def scale(peak: int, floor_db: float) -> float:
            if peak <= 0:
                return 0.0
            db = 20 * math.log10(peak / 32768)
            return max(0.0, min(1.0, (db - floor_db) / -floor_db))
        levels = (scale(rx, self.SPEAKER_METER_FLOOR_DB), scale(tx, self.MIC_METER_FLOOR_DB))
        self._levels_cache = (now, levels)
        return levels

    def set_rx_tap(self, tap) -> None:
        """Install (or remove with None) a non-blocking listener on decoded
        remote audio (for an optional listener); never blocks SCO."""
        self._bridge.rx_tap = tap

    def set_call_devices(self, output_sink: str, input_source: str):
        """Set which audio devices to use during calls."""
        self._call_output_sink  = output_sink
        self._call_input_source = input_source

    def set_echo_cancel(self, enabled: bool):
        """Route call audio through PipeWire's WebRTC echo canceller."""
        self._bridge.echo_cancel = bool(enabled)

    def set_call_volume(self, pct: int):
        """Set call volume (0-100). Applied immediately if a call is active."""
        pct = max(0, min(100, pct))
        self._call_volume = pct
        if self._active:
            self._apply_volume()

    def adjust_call_volume(self, delta: int):
        self.set_call_volume(self._call_volume + delta)

    @property
    def call_volume(self) -> int:
        return self._call_volume

    # ── Call lifecycle ────────────────────────────────────────────────────────

    def on_call_started(self, codec: int = CODEC_CVSD):
        logger.info("SCO audio: starting (codec=%s)",
                    "mSBC" if codec == self.CODEC_MSBC else "CVSD")
        if not self._device_path:
            logger.error("No device path set — cannot start SCO bridge")
            return

        with self._lock:
            self._call_wanted = True
            self._recovered = False
            self._call_codec = codec
            picks_at_start = getattr(self, "_codec_picks", 0)

        # Preferred: the link the phone opened itself (wait briefly for it).
        if self._pending_evt.wait(timeout=self.PHONE_LINK_WAIT_S):
            fd, pcodec = self._take_pending()
            if fd >= 0:
                if not sco_fd_alive(fd):
                    # The phone opened audio while the call was ringing and then
                    # closed it again. Using it would give a silent call.
                    logger.warning("The phone closed its audio link while the call was "
                                   "ringing — connecting audio from this computer instead")
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                else:
                    logger.info("Using phone-initiated SCO link")
                    if self._start_fd(fd, pcodec):
                        return
        if self._bridge.is_running:
            return   # accepted while we were waiting
        if self._ask_phone_for_audio():
            return
        # The phone may have picked a different codec (+BCS) since the call
        # started: the link we open must match it, or the call is silent.
        with self._lock:
            if getattr(self, "_codec_picks", 0) != picks_at_start:
                codec = self._codec
            self._call_codec = codec
        self._connect_from_here(codec)

    # Asking the phone (AT+BCC) is how HFP 1.6+ expects a hands-free unit to get
    # call audio. Opening the link ourselves right away collided with the
    # phone opening its own (seen on an answered incoming call): neither link
    # came up and the phone kept the audio. Give the phone this long first.
    ASK_PHONE_WAIT_S = 4.0
    request_audio = None          # set by the app: sends AT+BCC to the phone

    def _ask_phone_for_audio(self) -> bool:
        """Ask the phone to open call audio; True if it did (we accepted it)."""
        import time as _time
        ask = self.request_audio
        if ask is None:
            return False
        logger.info("Asking the phone to open the call audio")
        try:
            ask()
        except Exception as e:
            logger.debug("Could not ask the phone for audio: %s", e)
            return False
        deadline = _time.monotonic() + self.ASK_PHONE_WAIT_S
        while _time.monotonic() < deadline:
            with self._lock:
                if not self._call_wanted:
                    return True               # call ended meanwhile: nothing to do
            if self._bridge.is_running:
                logger.info("The phone opened the call audio")
                return True
            if self._pending_evt.wait(timeout=0.1):
                fd, pcodec = self._take_pending()
                if fd >= 0 and self._start_fd(fd, pcodec):
                    logger.info("The phone opened the call audio")
                    return True
        logger.info("The phone didn't open the call audio within %.0f s — opening it from here",
                    self.ASK_PHONE_WAIT_S)
        return False

    # How long to wait for the phone to open the call-audio link itself before
    # opening it from here. A phone that opens it does so within the same
    # second (HD calls); one that doesn't leaves the call on its own speaker
    # for as long as we wait, so this is kept short.
    PHONE_LINK_WAIT_S = 1.0
    RECOVER_WITHIN_S = 3.0      # a link that dies this soon after starting was stale
    REOPEN_GRACE_S = 1.5        # give the phone this long to reopen it itself

    def _on_link_lost(self, why: str, seconds_running: float):
        """The phone side closed the audio link. If that happened right at the
        start of a call that is still on, the link was stale: recover once.
        Later drops (e.g. audio moved to the handset on purpose) are left alone."""
        with self._lock:
            if not self._call_wanted or self._recovered or seconds_running > self.RECOVER_WITHIN_S:
                return
            self._recovered = True
            accepts = self._accept_count
            codec = self._call_codec
        threading.Thread(target=self._recover, args=(accepts, codec, why),
                         daemon=True, name="SCO-Recover").start()

    def _recover(self, accepts_before: int, codec: int, why: str):
        import time as _time
        _time.sleep(self.REOPEN_GRACE_S)
        with self._lock:
            if not self._call_wanted or self._accept_count != accepts_before \
                    or self._bridge.is_running:
                return          # call ended, or the phone reopened audio itself
        logger.warning("Call audio dropped right after it started (%s) — reconnecting "
                       "from this computer", why)
        self._connect_from_here(codec)

    # Opening call audio from here normally takes a second or two (8 tries of
    # up to 1 s at most). Past this, it is stuck: say so, with every thread's
    # stack in crash.log, instead of hanging silently.
    CONNECT_LIMIT_S = 15.0

    def _connect_from_here(self, codec: int):
        logger.info("Connecting call audio (SCO) from our side")
        result: dict = {}

        def run():
            try:
                result["ok"] = self._bridge.start(
                    device_path=self._device_path,
                    codec=codec,
                    output_sink=self._call_output_sink,
                    input_source=self._call_input_source,
                    bus=self._dbus_bus,
                    adapter_addr=self._adapter_addr,
                )
            except Exception as e:
                result["error"] = e

        worker = threading.Thread(target=run, daemon=True, name="SCO-Connect")
        worker.start()
        worker.join(self.CONNECT_LIMIT_S)
        if worker.is_alive():
            where = _dump_threads()
            logger.error("Call audio: opening the link from this computer is stuck after %.0f s "
                         "— giving up on it for this call%s", self.CONNECT_LIMIT_S,
                         f" (thread stacks in {where})" if where else "")
            return
        if "error" in result:
            e = result["error"]
            logger.error("SCO bridge raised an exception: %s", e, exc_info=e)
            return
        ok = result.get("ok", False)

        if ok:
            self._active = True
            self._transport = "computer-initiated SCO"
            self._apply_volume()
            logger.info("SCO audio running  out=%s  in=%s",
                        self._call_output_sink or "(default)",
                        self._call_input_source or "(default)")
        else:
            logger.error("SCO bridge failed to start")

    def on_call_ended(self):
        with self._lock:
            self._call_wanted = False
            self._close_pending_locked()
        if not self._active:
            return
        logger.info("SCO audio: stopping")
        self._bridge.stop()
        self._active = False
        self._restore_volume()

    def mute_microphone(self, muted: bool = True):
        src = self._call_input_source or "@DEFAULT_SOURCE@"
        self._run(["pactl", "set-source-mute", src, "1" if muted else "0"])

    # ── Internal ──────────────────────────────────────────────────────────────

    def _apply_volume(self):
        sink = self._call_output_sink or "@DEFAULT_SINK@"
        if self._volume_before is None:
            before = _sink_volume(sink)
            if before is not None:
                self._volume_before = (sink, before)
        self._run(["pactl", "set-sink-volume", sink, f"{self._call_volume}%"])

    def _restore_volume(self):
        """After the call: the speaker goes back to the volume it had, so music
        and video aren't left at the call volume."""
        saved, self._volume_before = self._volume_before, None
        if saved is not None:
            sink, pct = saved
            self._run(["pactl", "set-sink-volume", sink, f"{pct}%"])
            logger.info("Speaker volume restored to %d%%", pct)

    # ── pactl helpers ─────────────────────────────────────────────────────────

    def _find_pa_node(self, node_type: str, keyword: str) -> Optional[str]:
        try:
            out = subprocess.check_output(
                ["pactl", "list", node_type, "short"], text=True, timeout=3,
            )
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 2 and keyword.lower() in parts[1].lower():
                    return parts[1]
        except Exception as e:
            logger.debug("pactl %s search error: %s", node_type, e)
        return None

    @staticmethod
    def _run(cmd: list[str]):
        try:
            subprocess.run(cmd, check=False, timeout=5, capture_output=True)
        except Exception as e:
            logger.debug("Audio command error %s: %s", cmd, e)



def _sink_volume(sink: str) -> Optional[int]:
    """The sink's volume in % (first channel), or None if pactl can't say."""
    try:
        out = subprocess.run(["pactl", "get-sink-volume", sink], check=False, timeout=3,
                             capture_output=True, text=True).stdout
    except Exception:
        return None
    m = re.search(r"(\d+)%", out)
    return int(m.group(1)) if m else None


def _dump_threads() -> str:
    """Write every thread's Python stack to ~/.config/omnihook/crash.log and
    return its path ("" if that failed). Read-only: nothing is stopped."""
    import faulthandler
    import time
    path = os.path.expanduser("~/.config/omnihook/crash.log")
    try:
        with open(path, "a") as fh:
            fh.write(f"--- Stuck call audio {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
            fh.flush()
            faulthandler.dump_traceback(file=fh, all_threads=True)
        return path
    except Exception as e:
        logger.debug("Could not write thread stacks: %s", e)
        return ""
