#!/usr/bin/env python3
"""Review phone menus saved in learning mode.

    .venv/bin/python scripts/ivr_review.py            # every saved call, newest last
    .venv/bin/python scripts/ivr_review.py -n 3       # the last three
    .venv/bin/python scripts/ivr_review.py FILE.json  # one call

For each call: what was heard, what the reader got from it at the time,
what TODAY's reader gets from the same words (so fixes can be checked
against real calls), and which keys were pressed.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from intelligence.ivr import BREAK, analyse  # noqa: E402

REVIEW_DIR = Path.home() / ".config" / "handsfree" / "ivr-review"


def fmt(opts) -> str:
    return ", ".join(f"{k}: {label}" for k, label in opts) if opts else "—"


def show(path: Path) -> None:
    rec = json.loads(path.read_text())
    m = rec.get("metrics", {})
    print(f"\n=== {rec.get('started', '?')}  {rec.get('number', '?')}  ({path.name})")
    print(f"    {m.get('audio_seconds', '?')} s audio, {m.get('utterances', '?')} phrases, "
          f"{m.get('dropped_seconds', 0)} s dropped")
    recent: list[str] = []
    for e in rec.get("events", []):
        t = f"{e.get('t', 0):6.1f}s"
        if "heard" in e:
            text = e["heard"]
            now = analyse(f" {BREAK} ".join(recent[-2:] + [text]))
            now_opts = [[o.key, o.label] for o in now.options]
            print(f"{t}  heard: {text}")
            print(f"          read then: {fmt(e.get('read'))}")
            if now_opts != e.get("read"):
                print(f"          read now:  {fmt(now_opts)}")
            extra = []
            if e.get("prompt"):
                extra.append(f"asks for: {e['prompt']}")
            if e.get("hold"):
                extra.append("on hold")
            if e.get("say"):
                extra.append("you can say: " + " | ".join(e["say"]))
            if e.get("wait_minutes"):
                extra.append(f"wait {e['wait_minutes']} min")
            if extra:
                print("          " + "; ".join(extra))
            recent.append(text)
        elif "pressed" in e:
            shown = f' (shown as "{e["shown_as"]}")' if e.get("shown_as") else " (not offered)"
            print(f"{t}  PRESSED {e['pressed']}{shown}")
            if e.get("caption"):
                print(f"          was saying: {e['caption']}")
            recent = []
        elif "last_caption" in e:
            print(f"{t}  call ended while saying: {e['last_caption']}")
    print(f"    options at the end: {fmt([[k, l] for k, l, _live in rec.get('final_options', [])])}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="*", type=Path)
    ap.add_argument("-n", type=int, default=0, help="only the last N calls")
    a = ap.parse_args()
    files = a.files or sorted(REVIEW_DIR.glob("*.json"))
    if a.n:
        files = files[-a.n:]
    if not files:
        print(f"No saved phone menus yet. Start HandsFree with --ivr-learning (or set "
              f"dev_learning = true under [intelligence] in config.toml); calls are saved "
              f"to {REVIEW_DIR}")
        return
    for f in files:
        show(f)


if __name__ == "__main__":
    main()
