# Multi-call management (HFP three-way calling)

Status: implemented on `feat/ui-modernization`, 2026-12-18. Tested against
recorded Pixel 10 Pro handshake values. Not yet tried on a live second call.

## What the Pixel 10 Pro reports

| Handshake | Value | Meaning |
|---|---|---|
| `+BRSF` | 879 (0x36F) | three-way calling ✔, enhanced call status / AT+CLCC ✔, **enhanced call control ✘** (no AT+CHLD=1x/2x) |
| `+CHLD=?` | `(0,1,2,3)` | release held / reject waiting, end active + accept, hold / swap / accept, merge. **No 4 (transfer)** |

So on this phone HandsFree offers Hold, Answer-and-hold, End-and-answer,
Decline waiting, Swap, Merge, End current call, End held call, and Add caller.
Removing one person from a conference, private consultation and transfer only
appear on phones that advertise them. Diagnostics shows the full list.

## Architecture

```
SLC thread                         Qt main thread
──────────                         ──────────────
+CIEV call/callsetup/callheld ┐
+CCWA, +CLIP, RING (in call)  ├─► on_call_event ─► CallManager.on_event ─► debounce ─► AT+CLCC
OK / ERROR (in order)         ┘                                                       │
                                                  CallRegistry.reconcile ◄── complete reply
                                                           │
                                   AppState: calls, call_ops, pending_op, call_error, capabilities
                                                           │
                           MultiCallPanel (full + compact) · CallControls · tray · Diagnostics
```

- `telephony/model.py`: `CallSession` (stable `session_id`, HFP index,
  number, contact, direction, status, multiparty, connect time) and strict
  `+CLCC` parsing. One malformed row means the whole snapshot is ignored.
- `telephony/registry.py`: matches calls across snapshots by index *and*
  number/direction. HFP reuses indexes, and a connected call never goes back
  to ringing, so a reused index becomes a new session. A call is removed only
  when a complete successful snapshot no longer lists it. One empty reply
  during a call is retried twice before it counts.
- `telephony/capabilities.py`: capabilities from BRSF and CHLD.
  `available_operations()` combines what the phone supports with what the
  current calls allow. Unsafe operations are disabled, with the reason:
  *Decline* while another call is on hold would send AT+CHLD=0, which also ends
  the held call.
- `telephony/manager.py`: the only writer of the multi-call state. Operations
  run one at a time, show as pending until the phone answers OK/ERROR
  (6 s timeout), and then the call list is fetched again. **Nothing changes on
  screen until the phone reports it.** It also keeps `state.call` (the
  single-call screen) on the call you are talking to.
- `bluetooth/slc.py`: OK/ERROR are matched to commands in the order sent,
  which `AT+CLCC` needs to collect its rows. Two fixes to the single-call
  state machine:
  - A RING or CLIP during an active call is a waiting call, not a new session.
  - A second call that rings and is declined, or an added call that fails
    (callsetup 1/2/3 → 0 while active), no longer ends the first call. Before
    this, it tore down the active call's audio.
- `core/app.py`: when ending one call while others continue, HandsFree no
  longer resets the call screen and audio; it follows the phone. SCO stays as
  it is: the phone mixes all calls into the one audio link, so no extra audio
  streams are ever opened.

## Interface

- **Call screen**: during a waiting call, a banner with *Hold and answer*
  (primary), *End and answer* and *Decline*. With two calls, both are listed
  with status and timers, plus *Swap*, *Merge*, *End current call* and *End held
  call*, the last asking for confirmation. *Add* is in the controls row with one
  call or a conference. A conference is titled "Conference call" with the
  participants listed.
- **Compact window**: the same panel. With a call waiting it shows only the
  banner, buttons in two rows.
- **Tray**: "Hold and answer {name}", "Decline {name}", Swap calls, Merge
  calls, End held call, each shown only when available; "End current call"
  with more than one call.
- **Notification**: "Call waiting · {name}".

## Not done / next

- Live test with a real second call (waiting call, add caller, merge).
- Call log for the second call of a waiting-call answer. Currently only the
  first call and added calls are logged.
- Hold for Me and IVR work stays in the intelligence engine.
