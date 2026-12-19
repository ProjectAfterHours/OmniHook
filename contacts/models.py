"""Contact and CallLog data models."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional


@dataclass
class Contact:
    id: Optional[int] = None
    phone_uid: str = ""          # UID from vCard — stable identity across syncs
    display_name: str = ""       # Name from phone
    phone_number: str = ""       # Primary phone number (raw)
    phone_number_normalized: str = ""  # E.164-like, digits only
    custom_name: Optional[str] = None  # User-set rename; overrides display_name
    is_favorite: bool = False
    last_synced: Optional[str] = None
    raw_vcard: Optional[str] = None
    photo_data: Optional[bytes] = None  # Picture shown: yours if you chose one, else the phone's
    own_photo: bool = False             # photo_data is one you chose in HandsFree
    default_number: str = ""            # number chosen as this contact's default ("" = mobile)

    @property
    def effective_name(self) -> str:
        """Return custom name if set, otherwise display name, otherwise number."""
        return self.custom_name or self.display_name or self.phone_number

    @staticmethod
    def normalize_number(number: str) -> str:
        """Strip all non-digit characters except leading +."""
        number = number.strip()
        has_plus = number.startswith("+")
        digits = re.sub(r"\D", "", number)
        return ("+" + digits) if has_plus else digits


_VCARD_TEL = re.compile(r"^(?:item\d+\.)?TEL([^:\r\n]*):([^\r\n]+)\r?$", re.IGNORECASE | re.MULTILINE)


def vcard_numbers(raw_vcard: Optional[str]) -> list[str]:
    """Every TEL value on a vCard, in the order the phone listed them."""
    out = []
    for _params, value in _VCARD_TEL.findall(raw_vcard or ""):
        value = value.strip()
        if value.lower().startswith("tel:"):
            value = value[4:]
        if re.sub(r"\D", "", value):
            out.append(value)
    return out


@dataclass
class CallLog:
    id: Optional[int] = None
    direction: str = "incoming"     # "incoming" | "outgoing" | "missed"
    number: str = ""
    contact_id: Optional[int] = None
    started_at: str = ""
    duration_sec: int = 0
    source_uid: Optional[str] = None  # set for phone-synced entries

    @staticmethod
    def now_iso() -> str:
        return datetime.utcnow().isoformat()