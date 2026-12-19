"""Tests for contacts/store.py — uses an in-memory SQLite database."""
import tempfile
from pathlib import Path

import pytest

from contacts.models import Contact, CallLog
from contacts.store import ContactStore


@pytest.fixture
def store(tmp_path):
    db = tmp_path / "test.db"
    s = ContactStore(db)
    yield s
    s.close()


# ── Contact CRUD ──────────────────────────────────────────────────────────────

class TestUpsertContact:
    def test_insert_new_contact(self, store):
        c = Contact(phone_uid="uid1", display_name="Alice", phone_number="+1234567890")
        row_id = store.upsert_contact(c)
        assert row_id > 0
        assert store.count() == 1

    def test_upsert_updates_existing(self, store):
        c = Contact(phone_uid="uid1", display_name="Alice", phone_number="+1234567890")
        store.upsert_contact(c)
        c2 = Contact(phone_uid="uid1", display_name="Alice Updated", phone_number="+1234567890")
        store.upsert_contact(c2)
        assert store.count() == 1
        contacts = store.get_all()
        assert contacts[0].display_name == "Alice Updated"

    def test_upsert_does_not_overwrite_user_photo(self, store):
        c = Contact(phone_uid="uid1", display_name="Bob", phone_number="050", photo_data=b"pbap_1")
        cid = store.upsert_contact(c)
        store.set_contact_photo(cid, b"user_photo")          # chosen in HandsFree
        # Re-sync with a different phone photo: the user's choice still shows
        c2 = Contact(phone_uid="uid1", display_name="Bob", phone_number="050", photo_data=b"pbap_photo")
        store.upsert_contact(c2)
        contact = store.get_all()[0]
        assert contact.photo_data == b"user_photo"

    def test_upsert_fills_photo_when_null(self, store):
        c = Contact(phone_uid="uid1", display_name="Carol", phone_number="051", photo_data=None)
        store.upsert_contact(c)
        c2 = Contact(phone_uid="uid1", display_name="Carol", phone_number="051", photo_data=b"pbap_photo")
        store.upsert_contact(c2)
        contact = store.get_all()[0]
        assert contact.photo_data == b"pbap_photo"


class TestRenameDelete:
    def test_rename_contact(self, store):
        c = Contact(phone_uid="uid1", display_name="Dave", phone_number="052")
        cid = store.upsert_contact(c)
        store.rename_contact(cid, "Davey")
        contact = store.get_contact_by_id(cid)
        assert contact.custom_name == "Davey"
        assert contact.effective_name == "Davey"

    def test_clear_custom_name(self, store):
        c = Contact(phone_uid="uid1", display_name="Eve", phone_number="053")
        cid = store.upsert_contact(c)
        store.rename_contact(cid, "Evie")
        store.rename_contact(cid, None)
        contact = store.get_contact_by_id(cid)
        assert contact.custom_name is None

    def test_delete_contact(self, store):
        c = Contact(phone_uid="uid1", display_name="Frank", phone_number="054")
        cid = store.upsert_contact(c)
        store.delete_contact(cid)
        assert store.count() == 0
        assert store.get_contact_by_id(cid) is None


class TestLookupByNumber:
    def test_exact_match(self, store):
        c = Contact(phone_uid="uid1", display_name="Grace", phone_number="+972501234567")
        store.upsert_contact(c)
        found = store.lookup_by_number("+972501234567")
        assert found is not None
        assert found.display_name == "Grace"

    def test_plus_stripped_match(self, store):
        c = Contact(phone_uid="uid1", display_name="Hal", phone_number="972501234567")
        store.upsert_contact(c)
        found = store.lookup_by_number("+972501234567")
        assert found is not None

    def test_suffix_match(self, store):
        # Contact stored without country code
        c = Contact(phone_uid="uid1", display_name="Iris", phone_number="0501234567")
        store.upsert_contact(c)
        # Look up with country code
        found = store.lookup_by_number("+9720501234567")
        assert found is not None
        assert found.display_name == "Iris"

    def test_no_match_returns_none(self, store):
        assert store.lookup_by_number("+9999999999") is None


class TestSearch:
    def test_search_by_name(self, store):
        store.upsert_contact(Contact(phone_uid="u1", display_name="John Smith", phone_number="1"))
        store.upsert_contact(Contact(phone_uid="u2", display_name="Jane Doe", phone_number="2"))
        results = store.search("John")
        assert len(results) == 1
        assert results[0].display_name == "John Smith"

    def test_search_lowercase(self, store):
        store.upsert_contact(Contact(phone_uid="u1", display_name="John Smith", phone_number="1"))
        assert len(store.search("john")) == 1
        assert len(store.search("JOHN")) == 1
        assert len(store.search("JoHn")) == 1

    def test_search_custom_name_case_insensitive(self, store):
        c = Contact(phone_uid="u1", display_name="John Smith", phone_number="1")
        cid = store.upsert_contact(c)
        store.rename_contact(cid, "Johnny")
        assert len(store.search("johnny")) == 1
        assert len(store.search("JOHNNY")) == 1

    def test_search_by_number(self, store):
        store.upsert_contact(Contact(phone_uid="u1", display_name="Test", phone_number="0501234567"))
        results = store.search("0501")
        assert len(results) == 1

    def test_search_cyrillic_case_insensitive(self, store):
        store.upsert_contact(Contact(phone_uid="u1", display_name="Иван Петров", phone_number="1"))
        assert len(store.search("иван")) == 1
        assert len(store.search("ИВАН")) == 1
        assert len(store.search("Иван")) == 1

    def test_search_no_results(self, store):
        store.upsert_contact(Contact(phone_uid="u1", display_name="Alice", phone_number="1"))
        assert store.search("zzz") == []


# ── Call log ──────────────────────────────────────────────────────────────────

class TestLogCall:
    def test_log_and_retrieve(self, store):
        call_id = store.log_call("incoming", "+1234567890", "2024-01-01T10:00:00Z")
        assert call_id > 0
        logs = store.get_call_log()
        assert len(logs) == 1
        assert logs[0].direction == "incoming"
        assert logs[0].number == "+1234567890"

    def test_update_duration(self, store):
        call_id = store.log_call("incoming", "123", "2024-01-01T10:00:00Z")
        store.update_call_duration(call_id, 120)
        logs = store.get_call_log()
        assert logs[0].duration_sec == 120

    def test_update_direction(self, store):
        call_id = store.log_call("incoming", "123", "2024-01-01T10:00:00Z")
        store.update_call_direction(call_id, "missed")
        logs = store.get_call_log()
        assert logs[0].direction == "missed"


class TestUpsertCallLog:
    def test_insert_new(self, store):
        entry = CallLog(
            direction="incoming", number="+1234567890",
            started_at="2024-01-01T10:00:00Z", duration_sec=60,
            source_uid="pbap:incoming:+1234567890:2024-01-01T10:00:00Z",
        )
        inserted = store.upsert_call_log(entry)
        assert inserted is True
        assert len(store.get_call_log()) == 1

    def test_duplicate_skipped(self, store):
        entry = CallLog(
            direction="incoming", number="+1234567890",
            started_at="2024-01-01T10:00:00Z", duration_sec=60,
            source_uid="pbap:incoming:+1234567890:2024-01-01T10:00:00Z",
        )
        store.upsert_call_log(entry)
        inserted = store.upsert_call_log(entry)
        assert inserted is False
        assert len(store.get_call_log()) == 1

    def test_no_source_uid_skipped(self, store):
        entry = CallLog(direction="incoming", number="123", started_at="2024-01-01T10:00:00Z")
        inserted = store.upsert_call_log(entry)
        assert inserted is False

    def test_auto_resolves_contact_id(self, store):
        c = Contact(phone_uid="uid1", display_name="Alice", phone_number="+1234567890")
        cid = store.upsert_contact(c)
        entry = CallLog(
            direction="incoming", number="+1234567890",
            started_at="2024-01-01T10:00:00Z",
            source_uid="pbap:incoming:+1234567890:2024-01-01T10:00:00Z",
        )
        store.upsert_call_log(entry)
        logs = store.get_call_log()
        assert logs[0].contact_id == cid


class TestGetCallLogForNumber:
    def test_returns_logs_for_number(self, store):
        store.log_call("incoming", "+1234567890", "2024-01-01T10:00:00Z")
        store.log_call("outgoing", "+9876543210", "2024-01-01T11:00:00Z")
        logs = store.get_call_log_for_number("+1234567890")
        assert len(logs) == 1
        assert logs[0].number == "+1234567890"

    def test_returns_logs_by_contact_id(self, store):
        c = Contact(phone_uid="uid1", display_name="Alice", phone_number="+1234567890")
        cid = store.upsert_contact(c)
        call_id = store.log_call("incoming", "+1234567890", "2024-01-01T10:00:00Z", contact_id=cid)
        # Query by contact_id with a slightly different number
        logs = store.get_call_log_for_number("+9991234567", contact_id=cid)
        assert any(l.id == call_id for l in logs)


# ── Every number on a contact ─────────────────────────────────────────────────

VCARD = ("BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Jordan Example\r\nTEL;TYPE=WORK:+14085550123\r\n"
         "TEL;TYPE=CELL:+13305550177\r\nitem1.TEL;TYPE=HOME:(330) 555-0199\r\nEND:VCARD\r\n")


def _jordan(store):
    return store.upsert_contact(Contact(phone_uid="j", display_name="Jordan Example",
                                        phone_number="+14085550123", raw_vcard=VCARD))


def test_vcard_numbers_reads_every_tel():
    from contacts.models import vcard_numbers
    assert vcard_numbers(VCARD) == ["+14085550123", "+13305550177", "(330) 555-0199"]
    assert vcard_numbers(VCARD.replace("\r\n", "\n")) == ["+14085550123", "+13305550177",
                                                         "(330) 555-0199"]


def test_caller_id_matches_any_number(store):
    cid = _jordan(store)
    for n in ("+13305550177", "3305550177", "(330) 555-0199", "+14085550123"):
        assert store.lookup_by_number(n).id == cid, n
    assert store.numbers_for(cid) == ["+14085550123", "+13305550177", "3305550199"]


def test_first_listed_number_wins_when_shared(store):
    a = store.upsert_contact(Contact(phone_uid="a", display_name="Front Desk",
                                     phone_number="+13305550177"))
    _jordan(store)                        # lists the same number second
    assert store.lookup_by_number("+13305550177").id == a


def test_resync_and_delete_keep_numbers_current(store):
    cid = _jordan(store)
    store.upsert_contact(Contact(phone_uid="j", display_name="Jordan Example",
                                 phone_number="+14085550123",
                                 raw_vcard=VCARD.replace("+13305550177", "+13305550100")))
    assert store.lookup_by_number("+13305550177") is None
    assert store.lookup_by_number("+13305550100").id == cid
    store.delete_contact(cid)
    assert store.numbers_for(cid) == [] and store.lookup_by_number("+13305550100") is None


def test_existing_database_is_backfilled(tmp_path):
    db = tmp_path / "old.db"
    s = ContactStore(db)
    cid = _jordan(s)
    s._conn.execute("DELETE FROM contact_numbers")       # as saved before the table existed
    s._conn.commit()
    s.close()
    s = ContactStore(db)
    assert s.lookup_by_number("+13305550177").id == cid
    s.close()


def test_history_includes_calls_from_other_numbers(store):
    cid = _jordan(store)
    store.log_call("incoming", "+13305550177", "2026-12-18T10:00:00Z")   # from the mobile
    store.log_call("outgoing", "+14085550123", "2026-12-18T11:00:00Z")
    store.log_call("outgoing", "+12165550000", "2026-12-18T12:00:00Z")   # someone else
    got = [c.number for c in store.get_call_log_for_contact(cid)]
    assert got == ["+14085550123", "+13305550177"]


# ── Pictures follow the phone ─────────────────────────────────────────────────

def _pic(store, photo, keep=False):
    return store.upsert_contact(Contact(phone_uid="p", display_name="Pat",
                                        phone_number="+13305550101", photo_data=photo),
                                keep_photo=keep)


def test_phone_picture_updates_on_sync(store):
    cid = _pic(store, b"old")
    _pic(store, b"new")                                  # changed on the phone
    assert store.get_contact_by_id(cid).photo_data == b"new"
    _pic(store, None)                                    # removed on the phone
    assert store.get_contact_by_id(cid).photo_data is None


def test_own_picture_wins_and_can_be_undone(store):
    cid = _pic(store, b"phone1")
    store.set_contact_photo(cid, b"mine")
    _pic(store, b"phone2")
    c = store.get_contact_by_id(cid)
    assert c.photo_data == b"mine" and c.own_photo
    store.set_contact_photo(cid, None)                   # "Use phone's photo"
    c = store.get_contact_by_id(cid)
    assert c.photo_data == b"phone2" and not c.own_photo


def test_sync_without_any_pictures_keeps_saved_ones(store):
    cid = _pic(store, b"phone1")
    assert store.has_phone_photos()
    _pic(store, None, keep=True)
    assert store.get_contact_by_id(cid).photo_data == b"phone1"


# ── Default number ────────────────────────────────────────────────────────────

def test_default_number_survives_sync_and_falls_back(store):
    from core.services.suggest import preferred_entry
    cid = _jordan(store)
    assert preferred_entry(store.get_contact_by_id(cid), "US").label == "Mobile"
    store.set_default_number(cid, "+14085550123")                 # the work line
    _jordan(store)                                                # a sync
    c = store.get_contact_by_id(cid)
    assert c.default_number == "+14085550123"
    assert preferred_entry(c, "US").number == "+14085550123"
    # the chosen number disappears from the phone: back to the mobile
    store.upsert_contact(Contact(phone_uid="j", display_name="Jordan Example",
                                 phone_number="+14085550100",
                                 raw_vcard=VCARD.replace("+14085550123", "+14085550100")))
    assert preferred_entry(store.get_contact_by_id(cid), "US").label == "Mobile"
    store.set_default_number(cid, None)
    assert store.get_contact_by_id(cid).default_number == ""


def test_voice_dial_uses_default_number_first(store):
    from intelligence.voice_dial import contact_refs
    from intelligence.intents import pick_number
    cid = _jordan(store)
    ref = contact_refs(store.get_all(), "US")[0]
    assert pick_number(ref, "")[1] == "Mobile"                    # "call Jordan"
    assert pick_number(ref, "Work")[1] == "Work"                  # "call Jordan at work"
    store.set_default_number(cid, "+14085550123")
    ref = contact_refs(store.get_all(), "US")[0]
    assert pick_number(ref, "")[1] == "Work"
