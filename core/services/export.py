"""
Export contacts as a CSV in Google Contacts' import format.

Columns follow Google's template (the 36 columns of "Google Contacts Import
Template"). Numbered groups ("Phone 1 - Label", "Phone 1 - Value") are
repeated as "Phone 2 …", "Phone 3 …" right after the first, as many as the
contact with the most needs, so every number, email and address comes along.
Everything comes from the vCards HandsFree saved at the last sync; nothing is
read from or written to the phone.
"""
from __future__ import annotations

import csv
import logging
import re
from pathlib import Path
from typing import Iterable, Optional

logger = logging.getLogger(__name__)

# The template's columns, in order. Groups are written as "<Group> 1 - <Field>".
TEMPLATE = [
    "Name Prefix", "First Name", "Middle Name", "Last Name", "Name Suffix",
    "Phonetic First Name", "Phonetic Middle Name", "Phonetic Last Name", "Nickname", "File As",
    "E-mail 1 - Label", "E-mail 1 - Value",
    "Phone 1 - Label", "Phone 1 - Value",
    "Address 1 - Label", "Address 1 - Country", "Address 1 - Street",
    "Address 1 - Extended Address", "Address 1 - City", "Address 1 - Region",
    "Address 1 - Postal Code", "Address 1 - PO Box",
    "Organization Name", "Organization Title", "Organization Department", "Birthday",
    "Event 1 - Label", "Event 1 - Value",
    "Relation 1 - Label", "Relation 1 - Value",
    "Website 1 - Label", "Website 1 - Value",
    "Custom Field 1 - Label", "Custom Field 1 - Value",
    "Notes", "Labels",
]
_GROUP = re.compile(r"^(.+) 1 - (.+)$")

_PHONE_LABEL = {"CELL": "Mobile", "MOBILE": "Mobile", "IPHONE": "Mobile", "HOME": "Home",
                "WORK": "Work", "MAIN": "Main", "PAGER": "Pager", "OTHER": "Other"}
_SIMPLE_LABEL = {"HOME": "Home", "WORK": "Work", "OTHER": "Other", "X-HOME": "Home",
                 "X-WORK": "Work", "X-OTHER": "Other", "INTERNET": ""}
# Android relation / event types (ContactsContract)
_RELATION = {1: "Assistant", 2: "Brother", 3: "Child", 4: "Domestic Partner", 5: "Father",
             6: "Friend", 7: "Manager", 8: "Mother", 9: "Parent", 10: "Partner",
             11: "Referred By", 12: "Relative", 13: "Sister", 14: "Spouse"}
_EVENT = {1: "Anniversary", 2: "Other", 3: "Birthday"}


def _types(prop) -> list[str]:
    out = []
    for key, vals in (prop.params or {}).items():
        if key.upper() == "TYPE":
            for v in vals:
                out += [t.strip().upper() for t in str(v).split(",") if t.strip()]
        elif not vals:                      # vCard 2.1 bare types: TEL;CELL:
            out.append(key.upper())
    return out


def _phone_label(prop) -> str:
    t = _types(prop)
    if "FAX" in t:
        return "Work Fax" if "WORK" in t else ("Home Fax" if "HOME" in t else "Other Fax")
    return next((_PHONE_LABEL[x] for x in t if x in _PHONE_LABEL), "")


def _simple_label(prop) -> str:
    return next((_SIMPLE_LABEL[x] for x in _types(prop) if x in _SIMPLE_LABEL), "")


def _s(v) -> str:
    if v is None:
        return ""
    if isinstance(v, (list, tuple)):
        return " ".join(_s(x) for x in v if _s(x))
    return str(v).strip()


def _parse(raw: str):
    import vobject
    try:
        return vobject.readOne(raw, ignoreUnreadable=True)
    except Exception as e:                       # a damaged card: export what we know
        logger.debug("Export: couldn't read a vCard: %s", e)
        return None


def _contact_fields(contact) -> dict:
    """One contact → {column: value} plus repeated groups as lists."""
    f: dict = {"Phone": [], "E-mail": [], "Address": [], "Website": [], "Event": [],
               "Relation": [], "Custom Field": []}
    card = _parse(contact.raw_vcard) if contact.raw_vcard else None
    c = card.contents if card is not None else {}

    if "n" in c:
        n = c["n"][0].value
        f.update({"Name Prefix": _s(n.prefix), "First Name": _s(n.given),
                  "Middle Name": _s(n.additional), "Last Name": _s(n.family),
                  "Name Suffix": _s(n.suffix)})
    if not any(f.get(k) for k in ("First Name", "Last Name")):
        name = (c["fn"][0].value if "fn" in c else "") or contact.display_name or ""
        first, _, last = name.strip().partition(" ")
        f["First Name"], f["Last Name"] = first, last
    if "nickname" in c:
        f["Nickname"] = _s(c["nickname"][0].value)
    # A name changed in HandsFree is kept, so it isn't lost in the export.
    if contact.custom_name and contact.custom_name != contact.display_name:
        f["Nickname"] = f.get("Nickname") or contact.custom_name
        f["File As"] = contact.custom_name

    for p in c.get("tel", []):
        v = _s(p.value)
        if v.lower().startswith("tel:"):
            v = v[4:]
        if v:
            f["Phone"].append((_phone_label(p), v))
    if not f["Phone"] and contact.phone_number:
        f["Phone"].append(("", contact.phone_number))
    for p in c.get("email", []):
        if _s(p.value):
            f["E-mail"].append((_simple_label(p), _s(p.value)))
    for p in c.get("adr", []):
        a = p.value
        f["Address"].append((_simple_label(p), {
            "Country": _s(a.country), "Street": _s(a.street), "Extended Address": _s(a.extended),
            "City": _s(a.city), "Region": _s(a.region), "Postal Code": _s(a.code),
            "PO Box": _s(a.box)}))
    for p in c.get("url", []):
        if _s(p.value):
            f["Website"].append((_simple_label(p), _s(p.value)))
    if "org" in c:
        org = c["org"][0].value
        parts = org if isinstance(org, (list, tuple)) else [org]
        f["Organization Name"] = _s(parts[0]) if parts else ""
        f["Organization Department"] = " ".join(_s(x) for x in parts[1:] if _s(x))
    if "title" in c:
        f["Organization Title"] = _s(c["title"][0].value)
    if "bday" in c:
        f["Birthday"] = _s(c["bday"][0].value)
    if "note" in c:
        f["Notes"] = "\n".join(_s(p.value) for p in c["note"] if _s(p.value))
    for p in c.get("x-android-custom", []):
        parts = _s(p.value).split(";")
        kind = parts[0] if parts else ""
        value = parts[1] if len(parts) > 1 else ""
        try:
            t = int(parts[2]) if len(parts) > 2 and parts[2] else 0
        except ValueError:
            t = 0
        custom = parts[3] if len(parts) > 3 else ""
        if kind.endswith("/relation") and value:
            f["Relation"].append((_RELATION.get(t, custom), value))
        elif kind.endswith("/contact_event") and value:
            f["Event"].append((_EVENT.get(t, custom), value))
    f["Labels"] = "* myContacts" + (" ::: * starred" if contact.is_favorite else "")
    return f


_GROUP_FIELDS = {
    "Address": ["Label", "Country", "Street", "Extended Address", "City", "Region",
                "Postal Code", "PO Box"],
}


def _columns(counts: dict) -> list[str]:
    """The template's columns, each group repeated counts[group] times."""
    out, done = [], set()
    for col in TEMPLATE:
        m = _GROUP.match(col)
        if not m:
            out.append(col)
            continue
        group = m.group(1)
        if group in done:
            continue
        done.add(group)
        fields = _GROUP_FIELDS.get(group, ["Label", "Value"])
        for i in range(1, max(1, counts.get(group, 0)) + 1):
            out += [f"{group} {i} - {x}" for x in fields]
    return out


def google_csv_rows(contacts: Iterable) -> tuple[list[str], list[dict]]:
    rows = [_contact_fields(c) for c in contacts]
    counts = {g: max((len(r[g]) for r in rows), default=0)
              for g in ("Phone", "E-mail", "Address", "Website", "Event", "Relation", "Custom Field")}
    header = _columns(counts)
    out = []
    for r in rows:
        line = {k: v for k, v in r.items() if isinstance(v, str)}
        for group in counts:
            for i, (lab, val) in enumerate(r[group], 1):
                line[f"{group} {i} - Label"] = lab
                if isinstance(val, dict):
                    for k, v in val.items():
                        line[f"{group} {i} - {k}"] = v
                else:
                    line[f"{group} {i} - Value"] = val
        out.append(line)
    return header, out


def write_google_csv(path, contacts: Iterable) -> int:
    """Write the CSV; returns how many contacts were written."""
    header, rows = google_csv_rows(contacts)
    path = Path(path)
    tmp = path.with_name(path.name + ".part")
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=header, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)
    tmp.replace(path)                  # never leaves a half-written file behind
    return len(rows)


def default_filename(today: Optional[str] = None) -> str:
    import time
    return f"HandsFree contacts {today or time.strftime('%Y-%m-%d')}.csv"
