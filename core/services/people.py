"""Contact presentation helpers: initials, stable colours, photos."""
from __future__ import annotations

import base64
import re
import zlib
from typing import Optional

from contacts.models import Contact

# Muted, accessible hues for initials avatars (white text ≥ 4.5:1)
AVATAR_COLORS = ["#5b6ee1", "#1f8a70", "#b85c38", "#8e44ad", "#2d7fb8",
                 "#a8326e", "#5f7d1b", "#c0392b", "#4a6572", "#7a5c2e"]


def initials(name: str) -> str:
    words = [w for w in re.split(r"\s+", (name or "").strip()) if w]
    if not words:
        return "#"
    if not any(ch.isalpha() for ch in name):
        return "#"
    letters = [w[0] for w in words if w[0].isalpha()]
    if not letters:
        return "#"
    return (letters[0] + (letters[-1] if len(letters) > 1 else "")).upper()


def avatar_color(key: str) -> str:
    # crc32 is stable across runs (str hash() is salted per process)
    return AVATAR_COLORS[zlib.crc32((key or "").encode()) % len(AVATAR_COLORS)]


def vcard_photo(raw_vcard: Optional[str]) -> Optional[bytes]:
    """PHOTO data embedded in a vCard (base64), if any."""
    if not raw_vcard:
        return None
    try:
        unfolded = re.sub(r"\r?\n[ \t]", "", raw_vcard)
        for line in unfolded.splitlines():
            if line.upper().startswith("PHOTO"):
                colon = line.find(":")
                data = line[colon + 1:].strip() if colon >= 0 else ""
                if data and not data.lower().startswith(("http:", "https:")):
                    return base64.b64decode(data + "==")
    except Exception:
        pass
    return None


def photo_for(contact: Optional[Contact]) -> Optional[bytes]:
    if not contact:
        return None
    return contact.photo_data or vcard_photo(contact.raw_vcard)


def sort_key(contact: Contact) -> tuple:
    name = contact.effective_name or ""
    first = name[:1].upper()
    return (0 if first.isalpha() else 1, name.casefold())


def section_letter(contact: Contact) -> str:
    first = (contact.effective_name or "#")[:1].upper()
    return first if first.isalpha() else "#"
