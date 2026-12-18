"""Phone-menu parsing from recognized speech. Deterministic, no guessing.

Recognized text has no punctuation, e.g.
  "for billing press one for technical support press two"      (label first)
  "press one for billing press two to speak with an agent"     (key first)
Both orders are tried; the one where every option gets a sensible label wins.

Also spots input prompts ("enter your account number followed by pound"),
hold messages and wait-time announcements. Option labels never keep digit
runs, so account or card numbers read back by the system aren't stored.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

KEY_WORDS = {"zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4",
             "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
             "star": "*", "pound": "#", "hash": "#", "won": "1", "to": "2", "too": "2",
             "for": "4", "ate": "8"}
STRICT_KEYS = {k: v for k, v in KEY_WORDS.items() if k not in ("to", "too", "for", "won", "ate", "oh")}
# How the small speech model mishears keys on phone audio, seen in testing
# ("press free", "press neo", "press i'd", "press ah"). Only trusted straight
# after a verb, never elsewhere in a sentence.
AFTER_VERB = {"free": "3", "tree": "3", "neo": "0", "nero": "0", "zeros": "0", "i'd": "9",
              "nein": "9", "ah": "*", "stark": "*", "starr": "*", "start": "*", "stars": "*",
              "pounds": "#", "sex": "6", "sixth": "6", "wan": "1", "tue": "2"}
VERBS = {"press", "pressed", "presses", "dial", "select", "push", "enter", "choose"}
LEAD_WORDS = {"for", "to", "if", "about"}
LEADS = ("if you are calling about", "if you're calling about", "if you are calling to",
         "if you'd like to", "if you would like to", "if you want to", "if you need to",
         "if you have", "if you are a", "if you're a", "if you are", "if you're", "if you",
         "for", "to", "about")
PERSON = re.compile(r"\b(representative|agent|operator|associate|customer (service|care)|"
                    r"(speak|talk) (to|with) (a|an|someone|somebody|a live|a real|our)|live person|"
                    r"team member|specialist)\b")
REPEAT = re.compile(r"\b(repeat|(hear|here) (these|this|the) (options|menu) again|options again|"
                    r"main menu|previous menu)\b")
HOLD = re.compile(r"\b(please (continue to )?hold|your call is important|all (of |on |are )?our .{0,30}"
                  r"(are|is) (currently )?(busy|assisting|helping)|(assisting|helping) other "
                  r"(callers|customers|dollars)|next available|remain on the line|stay on the line)\b")
WAIT = re.compile(r"\b(estimated )?wait time (is|in|of|will be|is currently) (approximately |about |less than |more than )?"
                  r"(?P<n>[a-z0-9 -]+?) (minute|minutes|hour|hours)\b")
INPUT = re.compile(r"\b(please )?(enter|key in|type|say or enter|tell us) (your|the) "
                   r"(?P<what>[a-z ]{3,40}?)( followed by (the )?(?P<term>pound|hash|star)( key| sign)?|$| using| on| now| and| then)")
MENU_CHOICE = re.compile(r"\b(corresponding|option|selection|choice|menu|extension of|number of your)\b")
SENSITIVE = re.compile(r"\b(social security|ssn|pin|password|passcode|card number|security code|"
                       r"cvv|account number|date of birth|routing number)\b")
NUM_WORD = r"(zero|oh|one|two|three|four|five|six|seven|eight|nine|\d)"
DIGIT_RUN = re.compile(rf"\b{NUM_WORD}(\s+{NUM_WORD}){{3,}}\b")


@dataclass(frozen=True)
class MenuOption:
    key: str
    label: str
    person: bool = False
    repeat: bool = False


@dataclass(frozen=True)
class InputPrompt:
    what: str
    terminator: str = ""
    sensitive: bool = False


@dataclass
class Heard:
    options: list
    prompt: Optional[InputPrompt] = None
    on_hold: bool = False
    wait_minutes: Optional[int] = None
    say: list = field(default_factory=list)      # spoken choices ("you can say …")


def redact(text: str) -> str:
    return DIGIT_RUN.sub("…", text)


def _trim_preamble(words: list[str]) -> list[str]:
    """'thank you for calling … if you are calling about an order' → from the last lead-in."""
    if len(words) <= 8:
        return words
    for i in range(len(words) - 2, -1, -1):
        if words[i] == "if" and words[i + 1] == "you":
            return words[i:]
    tail_start = len(words) - 8
    for i in range(len(words) - 1, tail_start - 1, -1):
        if words[i] in ("for", "to"):
            return words[i:]
    return words[-8:]


def _clean_label(words: list[str]) -> str:
    words = _trim_preamble(words)
    t = " ".join(words).strip()
    t = re.sub(r"\b(say \w+( \w+)? or|or say \w+( \w+)?|please|now|at any time|or|and)$", "", t).strip()
    t = re.sub(r"^(please |or |and |otherwise |else |sorry |okay |ok |um |uh |so |well |"
               r"alright |thanks |thank you |oh )+", "", t).strip()
    for lead in LEADS:
        if t.startswith(lead + " "):
            t = t[len(lead) + 1:]
            break
    t = re.sub(r"\b(say \w+ or|or say \w+)\b", "", t).strip()
    t = re.sub(r"\s+", " ", t)
    return redact(t)


def _keys(words: list[str]):
    """Positions (verb_index, key_index, key) of 'press one', 'dial nine', 'pound key'…"""
    out = []
    for i, w in enumerate(words[:-1]):
        if w in VERBS:
            k = words[i + 1]
            nxt = words[i + 2] if i + 2 < len(words) else ""
            if w in ("choose", "select") and k == "one" and nxt in ("of", "from"):
                continue            # "please choose one of the following options"
            key = KEY_WORDS.get(k) if k not in ("to", "too", "for") else None
            if key is None:
                key = AFTER_VERB.get(k)
            if key is None and k in ("to", "too") and nxt not in VERBS:
                key = "2"           # nobody says "press to …": it's "press two. To …"
            if key is None and k == "for" and (nxt in LEAD_WORDS or nxt == ""):
                key = "4"           # "press four. For …" heard as "press for for …"
            if k.isdigit() and len(k) == 1:
                key = k
            if key is not None:
                # "press one one" style repeats aren't a menu; ignore keys followed by digits
                if i + 2 < len(words) and words[i + 2] in STRICT_KEYS and words[i + 1] != "star":
                    continue
                out.append((i, i + 1, key))
    return out


FILLER = {"sorry", "okay", "ok", "please", "thanks", "thank", "you", "um", "uh", "hello", "hi",
          "yes", "no", "so", "now", "again", "the", "a", "an", "i'm", "im", "oh", "well", "alright"}
# Spoken digits in a number-first list ("three shipment status … four billing …").
# "for"/"to"/"won"/"ate" only count where the sequence expects that number.
LIST_DIGITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
               "seven": 7, "eight": 8, "nine": 9}
# Marks where one recognised phrase ended and the next began when phrases are
# read together (IvrSession joins them with it). A list may run across it; the
# last item's label stops at it.
BREAK = "brk_"
LAST_LABEL_STOPS = {"your", "please", "if", "to", "you", "press", "say", "for", "thank", "we",
                    "our", "this", "the"}
LIST_SOUNDALIKE = {"won": 1, "to": 2, "too": 2, "for": 4, "free": 3, "tree": 3, "ate": 8, "sex": 6}


def _is_filler(label: str) -> bool:
    return all(w in FILLER for w in label.split())


def _numbered_list(words: list[str]) -> list[tuple[str, list[str]]]:
    """'three shipments status … for billing and payments five find a fedex
    location six get rates or seven more' → [(3, …), (4, …), (5, …), (6, …), (7, …)].
    Needs three or more numbers counting up by one (or two starting at one),
    each followed by words."""
    # three or more number words in a row are a spoken number (account,
    # phone, order…), never menu keys
    in_run = set()
    i = 0
    while i < len(words):
        j = i
        while j < len(words) and (words[j] in LIST_DIGITS or words[j].isdigit()):
            j += 1
        if j - i >= 3:
            in_run.update(range(i, j))
        i = max(j, i + 1)
    cands = []
    for i, w in enumerate(words):
        if i in in_run or w == BREAK:
            continue
        if w in LIST_DIGITS:
            cands.append((i, LIST_DIGITS[w], False))
        elif w in LIST_SOUNDALIKE:
            cands.append((i, LIST_SOUNDALIKE[w], True))
    best: list = []
    for start in range(len(cands)):
        i0, d0, soft0 = cands[start]
        if soft0:
            continue                       # a chain starts on a real number word
        chain = [(i0, d0)]
        for i, d, _soft in cands[start + 1:]:
            pi, pd = chain[-1]
            gap = sum(1 for k in range(pi + 1, i) if words[k] != BREAK)
            if d == pd + 1 and 1 <= gap <= 10:
                chain.append((i, d))
            elif i - pi > 11:
                break
        if len(chain) > len(best):
            best = chain
    if len(best) < 2:
        return []
    out = []
    two = len(best) == 2
    for n, (i, d) in enumerate(best):
        if n + 1 < len(best):
            end = best[n + 1][0]
        else:
            # last item: stop where the next sentence or a spoken number starts
            end = min(len(words), i + 9)
            for j in range(i + 1, end):
                if words[j] == BREAK or (j >= i + 2 and (j in in_run or words[j] in LAST_LABEL_STOPS)):
                    end = j
                    break
        ws = [w for w in words[i + 1:end] if w != BREAK]
        while ws and ws[-1] in ("or", "and", "press", "say", "for", "to", "too"):
            ws = ws[:-1]          # "…billing and payments for" ← start of the next item
        out.append((str(d), ws))
    if two and best[0][1] not in (0, 1):
        # Only two numbers, not from the start of a list (e.g. a phrase cut
        # mid-menu): both labels must be real phrases, so "two kids and
        # three dogs" isn't a menu.
        def solid(ws):
            return len([w for w in ws if w not in FILLER and w not in ("and", "or")]) >= 2
        if not all(solid(ws) for _k, ws in out):
            return []
    return out


def parse_menu(text: str) -> list[MenuOption]:
    """Both readings ("for X press N" and "N, X"), whichever finds more."""
    words = re.sub(r"[^\w\s']", " ", text.lower()).split()
    listed = _list_menu(words)
    pressed = _press_menu([w for w in words if w != BREAK])
    return listed if len(listed) > len(pressed) else pressed


def _list_menu(words: list[str]) -> list[MenuOption]:
    out: dict[str, MenuOption] = {}
    for key, ws in _numbered_list(words):
        label = _clean_label(ws)
        if not label or _is_filler(label) or len(label.split()) > 12:
            return []              # every item of a real list has a label
        out[key] = MenuOption(key, label, person=bool(PERSON.search(label)),
                              repeat=bool(REPEAT.search(label)))
    return list(out.values())


def _press_menu(words: list[str]) -> list[MenuOption]:
    keys = _keys(words)
    if not keys:
        return []
    # label-first: words between the previous key and this verb
    lf, prev = [], 0
    for vi, ki, key in keys:
        lf.append((key, words[prev:vi]))
        prev = ki + 1
    # key-first: words after this key up to the next verb
    kf = []
    for n, (vi, ki, key) in enumerate(keys):
        end = keys[n + 1][0] if n + 1 < len(keys) else len(words)
        kf.append((key, words[ki + 1:end]))

    def score(pairs, label_first):
        s = 0
        for _key, ws in pairs:
            if label_first:
                ws = _trim_preamble(ws)      # the greeting before the first option
            t = " ".join(ws)
            if not ws:
                s -= 3
            elif re.match(r"^(for|to|if|about)\b", t):
                s += 2
            if any(w in VERBS for w in ws):
                s -= 2              # swallowed another "press …": wrong reading
        return s

    pairs = kf if score(kf, False) > score(lf, True) else lf
    out: dict[str, MenuOption] = {}
    for key, ws in pairs:
        label = _clean_label(ws)
        # key-first: drop the next option's "for X" lead-in bleeding in
        if not label or _is_filler(label) or len(label.split()) > 12:
            continue
        out[key] = MenuOption(key, label, person=bool(PERSON.search(label)),
                              repeat=bool(REPEAT.search(label)))
    return list(out.values())


def _number(text: str) -> Optional[int]:
    text = text.strip()
    if text.isdigit():
        return int(text)
    small = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
             "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
             "thirty": 30, "forty": 40, "forty five": 45, "sixty": 60, "a few": 3, "an": 1, "a": 1}
    if text in small:
        return small[text]
    parts = text.split()
    if len(parts) == 2 and parts[0] in small and parts[1] in small and small[parts[0]] >= 20:
        return small[parts[0]] + small[parts[1]]
    return None


# ── spoken choices ("you can say schedule a pickup, get rates, …") ──
SAY_TRIGGER = re.compile(r"\b(?:you can (?:also )?say|you could (?:also )?say|you can ask for|"
                         r"say something like|(?:for example|for instance) you (?:can|could) say|"
                         r"just say|or say|for say)\b")
# A new choice usually starts with an action or a common topic word.
SAY_STARTS = {
    "schedule", "get", "find", "track", "cancel", "pay", "make", "change", "report", "check",
    "speak", "talk", "order", "return", "update", "open", "close", "activate", "reset", "ship",
    "create", "request", "file", "start", "set", "add", "remove", "transfer", "buy", "book",
    "billing", "shipment", "shipments", "claims", "claim", "technical", "account", "payments",
    "payment", "tracking", "returns", "refund", "refunds", "sales", "appointments", "appointment",
    "prescriptions", "balance", "hours", "directions", "rates", "more", "agent", "representative",
    "operator", "something",
}
SAY_VERBS = {
    "schedule", "get", "find", "track", "cancel", "pay", "make", "change", "report", "check",
    "speak", "talk", "order", "return", "update", "open", "close", "activate", "reset", "ship",
    "create", "request", "file", "start", "set", "add", "remove", "transfer", "buy", "book",
}
SAY_DANGLING = {"of", "a", "an", "the", "to", "for", "and", "or", "my", "your", "with", "from",
                "on", "in", "at", "i'm", "i", "um", "uh", "you"}


def parse_say(text: str) -> list[str]:
    """Spoken choices after "you can say …", split where a new one starts."""
    t = " ".join(w for w in text.lower().split() if w != BREAK)
    out: list[str] = []
    marks = list(SAY_TRIGGER.finditer(t))
    for n, m in enumerate(marks):
        end = marks[n + 1].start() if n + 1 < len(marks) else len(t)
        seg = t[m.end():end].split()
        trigger = m.group(0)
        if trigger in ("or say", "for say") and seg:
            seg = seg[:4]               # "or say more options" — short tail
        cur: list[str] = []
        for w in seg:
            if w == "or":
                if cur:
                    out.append(" ".join(cur))
                cur = []
                continue
            lone_verb = len(cur) == 1 and cur[0] in SAY_VERBS      # "get rates", not "get" | "rates"
            if cur and not lone_verb and w in SAY_STARTS \
                    and cur[-1] not in ("a", "the", "to", "my", "your", "of", "and"):
                out.append(" ".join(cur))
                cur = []
            cur.append(w)
        if cur:
            out.append(" ".join(cur))
    seen, clean = set(), []
    for c in out:
        ws = c.split()
        if ws and ws[-1] in SAY_DANGLING:
            continue                    # cut off mid-phrase ("i'm one of …")
        c = redact(" ".join(ws))
        if len(ws) >= 1 and not _is_filler(c) and c not in seen and len(ws) <= 8 \
                and not (len(ws) == 1 and ws[0] not in SAY_STARTS and len(ws[0]) < 6):
            seen.add(c)
            clean.append(c)
    return clean


def analyse(text: str) -> Heard:
    t = re.sub(r"[^\w\s']", " ", text.lower())
    t = re.sub(r"\s+", " ", t).strip()
    h = Heard(options=parse_menu(t))
    h.say = parse_say(t)
    m = INPUT.search(t)
    if m and MENU_CHOICE.search(m.group("what")):
        m = None             # "enter the corresponding number" = pick a menu key, not data
    if m:
        what = redact(m.group("what").strip())
        term = {"pound": "#", "hash": "#", "star": "*"}.get(m.group("term") or "", "")
        h.prompt = InputPrompt(what, term, bool(SENSITIVE.search(what)))
    h.on_hold = bool(HOLD.search(t))
    w = WAIT.search(t)
    if w:
        h.wait_minutes = _number(w.group("n"))
        if "hour" in w.group(0) and h.wait_minutes is not None:
            h.wait_minutes *= 60
    return h
