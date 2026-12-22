"""Problem reports: nothing personal leaves the computer."""
from core.services.report import redact


def test_numbers_addresses_emails_and_ids_removed():
    t = ("Calls: +1 (330) 555-0101 and 216.555.0123 from 13305550199\n"
         "Device AA:BB:CC:11:22:33 dev_AA_BB_CC_11_22_33 serial 4A1B2C3D4E5F6A7B\n"
         "mail someone@example.com; mSBC 16 kHz, 120 packets, version 2.0.9")
    r = redact(t)
    for gone in ("555-0101", "555.0123", "13305550199", "AA:BB:CC", "AA_BB_CC",
                 "4A1B2C3D4E5F6A7B", "someone@example.com"):
        assert gone not in r
    assert "mSBC 16 kHz, 120 packets, version 2.0.9" in r          # ordinary details stay


def test_contact_names_removed_whole_and_in_part():
    r = redact("Calling Elena Petrova; Elena answered; Bob Chen busy; Al", ["Elena Petrova", "Elena", "Al"])
    assert "Elena" not in r and "Petrova" not in r
    assert "Bob Chen" in r and r.endswith("Al")                    # too short to touch
