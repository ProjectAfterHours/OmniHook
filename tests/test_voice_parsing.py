"""Spoken numbers and voice-dial intents (offline, deterministic)."""
import pytest

from intelligence.intents import ContactRef, normalise, parse, pick_number, resolve
from intelligence.numbers import parse_spoken_number, parse_vanity


@pytest.mark.parametrize("spoken,digits", [
    ("five five five one two one two", "5551212"),
    ("three three oh five five five oh one oh one", "3305550101"),
    ("double five five one two one two", "5551212"),
    ("triple zero", "000"),
    ("nine one one", "911"),
    ("plus forty four two oh seven nine four six oh nine five eight", "+442079460958"),
    ("one eight hundred four six two four seven two six", "18004624726"),
    ("eighteen hundred", "1800"),
    ("two one six five five five oh one two three", "2165550123"),
    ("five five five, one two one two", "5551212"),
    ("555 1212", "5551212"),
    ("star six seven", "*67"),
    ("nineteen eighty four", "1984"),
    ("twenty oh seven", "2007"),
    ("won to tree for", "1234"),
])
def test_spoken_numbers(spoken, digits):
    assert parse_spoken_number(spoken).digits == digits


@pytest.mark.parametrize("spoken", ["mom", "call bob", "five apples", "one", "", "plus", "double"])
def test_not_numbers(spoken):
    assert parse_spoken_number(spoken) is None


def test_extension():
    n = parse_spoken_number("two one six five five five oh one two three extension two two")
    assert n.digits == "2165550123" and n.extension == "22" and n.dial_string.endswith("ext 22")


def test_vanity():
    assert parse_vanity("one eight hundred go cisco") == "1800GOCISCO"
    assert parse_vanity("call mom") is None


C = [ContactRef(1, "Bob Chen", (("Mobile", "+12165550123"), ("Work", "+12165550999"))),
     ContactRef(2, "Alice Anders", (("Mobile", "+13305550101"),), nickname="Ally"),
     ContactRef(3, "Bob Smith", (("Home", "+13305550777"),)),
     ContactRef(4, "Elena Petrova", (("Mobile", "+359888123456"),))]


def test_normalise_strips_politeness_and_verbs():
    assert normalise("Hey, could you please call Bob Chen please") == "bob chen"
    assert normalise("Dial 555 1212") == "555 1212"


def test_full_name_on_type():
    p = parse("call bob chen at work", C)
    c, cands = resolve(p)
    assert c.contact_id == 1 and not cands
    assert pick_number(c, p.number_type) == ("+12165550999", "Work", True)


def test_ambiguous_first_name_needs_choice():
    c, cands = resolve(parse("call bob", C))
    assert c is None and {x.contact_id for x in cands} == {1, 3}


def test_misheard_name_still_matches():
    c, _ = resolve(parse("call elena petrov", C))
    assert c.contact_id == 4


def test_nickname():
    c, _ = resolve(parse("call ally", C))
    assert c.contact_id == 2


def test_number_type_missing_reports_not_exact():
    c, _ = resolve(parse("call alice at home", C))
    assert pick_number(c, "Home") == ("+13305550101", "Mobile", False)


def test_unknown():
    assert parse("call zebulon", C).kind == "unknown"
    assert parse("", C).kind == "unknown"


def test_number_intent():
    p = parse("dial plus forty four two oh seven nine four six oh nine five eight", C)
    assert p.kind == "number" and p.number == "+442079460958"


def test_clipped_or_padded_start_still_understood():
    from intelligence import intents
    refs = [intents.ContactRef(1, "Bob Chen", (("Mobile", "+12165550123"),)),
            intents.ContactRef(2, "Mom", (("Mobile", "+13305550143"),))]
    for t in ("i'll bob chen", "uh call mom", "colin bob chen", "so call two one six five five five zero one two three"):
        assert intents.parse(t, refs).kind in ("contact", "number"), t
    assert intents.parse("what's the weather", refs).kind == "unknown"


@pytest.mark.parametrize("said,kind", [
    ("call bob chen office", "Work"), ("call bob chen at the office", "Work"),
    ("call bob chen mobile", "Mobile"), ("call bob chen on his cell", "Mobile"),
    ("call bob chen home", "Home"), ("phone bob chen at work", "Work"),
])
def test_number_type_words(said, kind):
    refs = [ContactRef(1, "Bob Chen", (("Work", "+14085550100"), ("Mobile", "+13305550101"),
                                       ("Home", "+13305550102")), "")]
    p = parse(said, refs)
    assert p.kind == "contact" and p.number_type == kind and p.name_query == "bob chen"
