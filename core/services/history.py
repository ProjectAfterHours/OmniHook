"""Call history presentation: grouping, labels, durations (pure functions)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Callable, Iterable, Optional

from contacts.models import CallLog, Contact


@dataclass(frozen=True)
class RecentItem:
    entry: CallLog
    name: str                 # contact name, or formatted number
    number_display: str
    contact: Optional[Contact]
    when: Optional[datetime]  # local time
    group: str                # Today / Yesterday / weekday / date
    time_label: str
    duration_label: str


def parse_utc(ts: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone()
    except Exception:
        return None


def group_label(d: date, today: date) -> str:
    if d == today:
        return "Today"
    if d == today - timedelta(days=1):
        return "Yesterday"
    if today - d < timedelta(days=7):
        return d.strftime("%A")
    if d.year == today.year:
        return d.strftime("%B %-d")
    return d.strftime("%B %-d, %Y")


def duration_label(sec: int) -> str:
    if sec <= 0:
        return ""
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def build_recents(
    entries: Iterable[CallLog],
    resolve: Callable[[CallLog], Optional[Contact]],
    fmt_number: Callable[[str], str],
    today: Optional[date] = None,
) -> list[RecentItem]:
    today = today or datetime.now().date()
    out = []
    for e in entries:
        contact = resolve(e)
        when = parse_utc(e.started_at)
        num = fmt_number(e.number) if e.number else "Unknown"
        out.append(RecentItem(
            entry=e,
            name=contact.effective_name if contact else num,
            number_display=num,
            contact=contact,
            when=when,
            group=group_label(when.date(), today) if when else "Earlier",
            time_label=when.strftime("%-I:%M %p") if when else "",
            duration_label=duration_label(e.duration_sec),
        ))
    return out


def format_timer(sec: int) -> str:
    h, rem = divmod(max(0, sec), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"
