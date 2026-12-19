"""Contacts → Google Contacts CSV (made-up contacts only)."""
import csv

from contacts.models import Contact
from core.services import export

CARD = (
    "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Dr. Jordan Q Example Jr.\r\n"
    "N:Example;Jordan;Q;Dr.;Jr.\r\nORG:Acme Corp;Field Ops\r\nTITLE:Engineer\r\n"
    "TEL;TYPE=WORK:+1 408-555-0123\r\nTEL;TYPE=CELL:+1 330-555-0177\r\n"
    "TEL;TYPE=WORK,FAX:+1 408-555-0199\r\n"
    "EMAIL;TYPE=WORK:jordan@example.com\r\nEMAIL:jq@example.org\r\n"
    "ADR;TYPE=HOME:;Apt 2;12 Main St;Akron;OH;44308;USA\r\n"
    "URL:https://example.com\r\nBDAY:1980-05-17\r\n"
    "NOTE:Met at the conference\\, 2024\r\n"
    "X-ANDROID-CUSTOM:vnd.android.cursor.item/relation;Sam Example;14;;;;;;;;;;;;;\r\n"
    "END:VCARD\r\n")


def _contacts():
    a = Contact(id=1, phone_uid="a", display_name="Dr. Jordan Q Example Jr.",
                phone_number="+1 408-555-0123", raw_vcard=CARD, is_favorite=True)
    b = Contact(id=2, phone_uid="b", display_name="Pat Plain", phone_number="+13305550101")
    return [a, b]


def test_columns_follow_template_with_repeated_groups():
    header, rows = export.google_csv_rows(_contacts())
    assert header[:12] == export.TEMPLATE[:12]
    assert header[10:14] == ["E-mail 1 - Label", "E-mail 1 - Value", "E-mail 2 - Label",
                             "E-mail 2 - Value"]
    i = header.index("Phone 1 - Label")
    assert header[i:i + 6] == ["Phone 1 - Label", "Phone 1 - Value", "Phone 2 - Label",
                             "Phone 2 - Value", "Phone 3 - Label", "Phone 3 - Value"]
    # without the extra repeats, exactly the template
    import re
    base = [h for h in header if not re.match(r"^\w[\w -]* [2-9] - ", h)]
    assert base == export.TEMPLATE


def test_contact_fields():
    header, rows = export.google_csv_rows(_contacts())
    r = rows[0]
    assert (r["Name Prefix"], r["First Name"], r["Middle Name"], r["Last Name"], r["Name Suffix"]) \
        == ("Dr.", "Jordan", "Q", "Example", "Jr.")
    assert [(r[f"Phone {i} - Label"], r[f"Phone {i} - Value"]) for i in (1, 2, 3)] == \
        [("Work", "+1 408-555-0123"), ("Mobile", "+1 330-555-0177"), ("Work Fax", "+1 408-555-0199")]
    assert (r["E-mail 1 - Label"], r["E-mail 1 - Value"]) == ("Work", "jordan@example.com")
    assert r["E-mail 2 - Value"] == "jq@example.org"
    assert (r["Address 1 - Label"], r["Address 1 - Street"], r["Address 1 - Extended Address"],
            r["Address 1 - City"], r["Address 1 - Region"], r["Address 1 - Postal Code"],
            r["Address 1 - Country"]) == ("Home", "12 Main St", "Apt 2", "Akron", "OH", "44308", "USA")
    assert (r["Organization Name"], r["Organization Department"], r["Organization Title"]) == \
        ("Acme Corp", "Field Ops", "Engineer")
    assert r["Birthday"] == "1980-05-17" and r["Notes"] == "Met at the conference, 2024"
    assert (r["Relation 1 - Label"], r["Relation 1 - Value"]) == ("Spouse", "Sam Example")
    assert r["Website 1 - Value"] == "https://example.com"
    assert r["Labels"] == "* myContacts ::: * starred"
    plain = rows[1]
    assert (plain["First Name"], plain["Last Name"], plain["Phone 1 - Value"]) == \
        ("Pat", "Plain", "+13305550101")


def test_renamed_contact_keeps_handsfree_name():
    c = Contact(id=3, phone_uid="c", display_name="Robert Smith", phone_number="+13305550111",
                custom_name="Bob (plumber)")
    _h, rows = export.google_csv_rows([c])
    assert rows[0]["Nickname"] == "Bob (plumber)" and rows[0]["File As"] == "Bob (plumber)"


def test_write_reads_back(tmp_path):
    p = tmp_path / "out.csv"
    assert export.write_google_csv(p, _contacts()) == 2
    rows = list(csv.DictReader(open(p, encoding="utf-8", newline="")))
    assert len(rows) == 2 and rows[0]["Phone 2 - Value"] == "+1 330-555-0177"
    assert not (tmp_path / "out.csv.part").exists()
