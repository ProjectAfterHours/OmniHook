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


# Transcripts from the offline end-to-end check (synthesized menus through the
# small Vosk model), with its real mishearings.
def test_misheard_keys_after_press():
    t = ("thank you for calling north wind bonk please listen carefully on our options have changed "
         "for account balances on brief and transaction press one to report that lost or stolen card "
         "press two for mortgages and loans press free to speak with a representative press neo tokyo")
    got = {o.key: o.label for o in parse_menu(t)}
    assert got["1"].startswith("account balances")
    assert got["2"] == "report that lost or stolen card"
    assert got["3"] == "mortgages and loans"
    assert got["0"] == "speak with a representative"


def test_press_to_is_two_and_press_id_is_nine():
    t = "for checking accounts press one for savings accounts pressed to return to the main menu press i'd"
    got = {o.key: o.label for o in parse_menu(t)}
    assert got == {"1": "checking accounts", "2": "savings accounts", "9": "return to the main menu"}


def test_repeat_option_heard_as_ah():
    opts = parse_menu("the options again press ah")
    assert opts and opts[0].key == "*" and opts[0].repeat


def test_hold_and_wait_with_mishearings():
    h = analyse("all on our representative are currently assisting other dollars "
                "your estimated wait time in five minutes")
    assert h.on_hold and h.wait_minutes == 5


def test_misheard_words_not_keys_outside_press():
    # "free" and "ah" only count straight after a verb
    assert [(o.key, o.label) for o in parse_menu("for a free quote press one")] == [("1", "a free quote")]


def test_number_first_list_fedex_style():
    # live caption from a real call (FedEx), with "four" heard as "for"
    t = ("three shipments status and delivery information for billing and payments "
         "five find a fedex location six get rates or seven more")
    got = {o.key: o.label for o in parse_menu(t)}
    assert got == {"3": "shipments status and delivery information", "4": "billing and payments",
                   "5": "find a fedex location", "6": "get rates", "7": "more"}


def test_number_first_needs_a_real_sequence():
    assert parse_menu("it takes three or four days and costs five dollars") == []
    assert parse_menu("one two three four") == []           # counting, no labels
    assert parse_menu("my order number is one two three") == []


def test_filler_labels_dropped():
    assert parse_menu("sorry press one") == []
    assert [(o.key, o.label) for o in parse_menu("sorry for billing press one")] == [("1", "billing")]


def test_number_first_list_split_across_phrases():
    got = {o.key: o.label for o in parse_menu("to track a package one track two schedule a pickup")}
    assert got == {"1": "track", "2": "schedule a pickup"}
    assert parse_menu("i have two kids and three dogs") == []


def test_fedex_partial_caption_two_items_mid_menu():
    # in-progress phrase from the second FedEx call
    got = {o.key: o.label for o in parse_menu(
        "three shipments status and delivery information for billing and payments for")}
    assert got == {"3": "shipments status and delivery information", "4": "billing and payments"}


def test_menu_choice_is_not_an_input_prompt():
    assert analyse("please say or enter the corresponding number").prompt is None
    assert analyse("enter the number of your selection").prompt is None
    assert analyse("please enter your account number followed by pound").prompt is not None


def test_spoken_number_not_read_as_menu_keys():
    t = ("three shipment status four billing and payments "
         "your account number is one two three four five six seven")
    assert {o.key: o.label for o in parse_menu(t)} == {"3": "shipment status",
                                                       "4": "billing and payments"}


def test_spoken_choices_fedex():
    from intelligence.ivr import parse_say
    assert parse_say(
        "sorry about that let's try something different what can i help you with you can say schedule "
        "of pick up get a shipment from a fedex location shipments status than delivery information "
        "billing and payments") == ["schedule of pick up", "get a shipment from a fedex location",
                                    "shipments status than delivery information", "billing and payments"]
    assert parse_say("for example you could say find the nearest fedex location or i'm one of") == \
        ["find the nearest fedex location"]                      # cut-off tail dropped
    assert parse_say("you can also say technical support fedex office water supplies claims get the "
                     "status of a pick up cancel a pick up for say even more options")[-3:] == \
        ["get the status of a pick up", "cancel a pick up", "more options"]
    assert parse_say("for billing press one for sales press two") == []


def test_spoken_choice_verb_keeps_its_object():
    from intelligence.ivr import parse_say
    assert parse_say("you can say find a fedex location get rates or say more options") == \
        ["find a fedex location", "get rates", "more options"]
