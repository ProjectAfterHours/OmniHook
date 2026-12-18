# Local call intelligence

Status: implemented on `feat/ui-modernization`, 2026-12-18. Unit-tested with
fake audio; the real model loads (0.3 s) and runs. Not yet tried with a live
voice or a real phone menu.

## Requirements (Settings › Voice & call intelligence)

| Piece | What | Where |
|---|---|---|
| Speech engine | Vosk 0.3.45, offline recognizer (Apache 2.0) | `pip install vosk` in HandsFree's virtualenv |
| Speech model | `vosk-model-small-en-us-0.15`: 41 MB download, 71 MB unpacked | `~/.local/share/handsfree/models/`; Install/Remove in Settings |
| Microphone capture | `parec` (PipeWire's PulseAudio layer) | already installed |

The card shows what is installed and offers Install (with progress and
Cancel) or Remove. Voice dialing and the phone menu assistant are greyed
out until both are present. The download is checked before it is unpacked
(no absolute paths, no `..`, no links, size cap) into a fresh temp folder.

## Voice dialing (`intelligence/voice_dial.py`)

- Microphone button in the dialer and the compact window. It appears only
  when voice dialing is on *and* the model is installed (via
  `core.intelligence.registry`).
- Push to talk: listens on the selected microphone until you stop speaking
  (or 7 s), then recognizes offline.
- Numbers (`numbers.py`): "five five five…", "oh", "double five", "triple
  zero", "plus forty four…", "one eight hundred…", "star", "pound",
  "extension 22", and vanity words ("one eight hundred go cisco").
- Names (`intents.py`): first, last, full and nickname with fuzzy matching,
  plus "on mobile / at work / home". If the type is missing it says so ("No
  work number; using Mobile"). Close matches → you choose from the
  suggestions list.
- **Never dials by itself.** The result fills the number field and the call
  button reads **Confirm call**.
- Refuses during a call (the microphone belongs to the call).

## Phone menu assistant (Smart IVR)

```
SCO thread: decode → write(pcm) ─┬─► speaker (unchanged)
                                 └─► PcmTap.offer(pcm)   O(1) deque append, bounded 3 s, drop-oldest
worker thread: PcmTap.read → Vosk (16 kHz mSBC / 8 kHz CVSD) → text
Qt thread: ivr.analyse(text) → IvrSession → "Phone menu" panel beside the call
```

- Off by default. Starts when a call connects if enabled. Hears **only the
  other side** (decoded remote audio, never your microphone), so nothing
  said on the call can trigger a local command.
- The tap can't hurt the call: `offer()` never blocks (measured well under
  50 µs), and a listener that throws is removed and the audio continues.
- `ivr.py` parses both "press one for billing" and "for billing press one"
  orders, star and pound, "say … or press", long welcome preambles, "talk to
  a person" options (marked **Person**), repeat options, input prompts
  ("enter your account number followed by pound": flagged sensitive, you
  type it yourself), hold messages and wait times.
- Options are buttons that send the key through the normal keypad path.
  **Nothing is pressed automatically.**
- `ivr_store.py` (`~/.config/handsfree/ivr.db`) remembers option keys and
  labels per number and menu position. Remembered options show dashed and
  marked "earlier" until heard again on this call. Digit runs are removed
  from labels, so readbacks of account numbers aren't stored. Entries expire
  after 180 days. Turn off with "Remember phone menus".
- Metrics are logged at the end of each call: audio seconds, real-time
  factor, seconds dropped, phrases, options.

## Privacy

Everything is local. No audio is written anywhere. Transcripts are parsed
and discarded unless "Keep what was heard in the log" is on (off by default).

## Later phases (not built)

Live captions, Hold for Me (alert when a person picks up), and human-vs-machine
detection fit the same tap and session and can register as further
`CallPanel`s.
