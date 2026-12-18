"""Phone-menu parsing (deterministic)."""
import pytest

from intelligence.ivr import analyse, parse_menu, redact


def opts(text):
    return {o.key: o.label for o in parse_menu(text)}


def test_label_first():
    assert opts("for billing press one for technical support press two") == \
        {"1": "billing", "2": "technical support"}


def test_key_first():
    assert opts("press one for billing press two to speak with an agent") == \
        {"1": "billing", "2": "speak with an agent"}


def test_mixed_sentence_with_preamble():
    t = ("thank you for calling acme please listen carefully as our menu options have changed "
         "if you are calling about an existing order press one to place a new order press two "
         "for all other questions press zero")
    o = opts(t)
    assert o["2"] == "place a new order" and o["0"] == "all other questions"
    assert "existing order" in o["1"]


def test_person_and_repeat_flags():
    ms = parse_menu("press zero to speak with a representative press nine to repeat these options")
    by = {m.key: m for m in ms}
    assert by["0"].person and not by["0"].repeat
    assert by["9"].repeat


def test_star_and_pound():
    assert opts("to return to the main menu press star") == {"*": "return to the main menu"}
    assert opts("press pound to skip") == {"#": "skip"}


def test_say_or_press():
    assert opts("for billing say billing or press one")["1"] == "billing"


def test_no_menu():
    assert parse_menu("hello how can i help you today") == []
    assert parse_menu("") == []


def test_input_prompt_sensitive_and_terminator():
    h = analyse("please enter your account number followed by the pound key")
    assert h.prompt.what == "account number" and h.prompt.terminator == "#" and h.prompt.sensitive
    h = analyse("please enter your zip code now")
    assert h.prompt.what == "zip code" and not h.prompt.sensitive


def test_hold_and_wait():
    h = analyse("your call is important to us the estimated wait time is approximately twelve minutes")
    assert h.on_hold and h.wait_minutes == 12
    h = analyse("all of our representatives are currently busy please continue to hold")
    assert h.on_hold
    assert analyse("estimated wait time is forty five minutes").wait_minutes == 45


def test_redacts_number_readback():
    assert redact("your account ending in four five six seven eight") == "your account ending in …"
    o = opts("to confirm account one two three four five press one")
    assert "one two three" not in o["1"] and "…" in o["1"]
