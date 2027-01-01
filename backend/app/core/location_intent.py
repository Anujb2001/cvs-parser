"""Recognise location questions about a mobile number in the AI query bar.

"Where was 9876543210 on 07-07-2026?", "night stay of 9876543210",
"who was travelling with 9876543210" and similar are answered by the
location queries in app.api.locations instead of the LLM: they are exact,
instant, and the result is drawn on the map.

Anything that is not clearly a location question about one number returns
None and goes to the LLM as before.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import List, Optional, Tuple

# Indian mobile number: optional +91 / 91 / 0, then 10 digits starting 6-9,
# possibly written in groups ("98765 43210", "98765-43210")
NUMBER_RE = re.compile(r"(?<![\d.])(?:\+?91[\s-]?|0)?([6-9](?:[\s-]?\d){9})(?![\d.])")

# Checked in order: the first group with a match decides the mode
MODE_PATTERNS: List[Tuple[str, re.Pattern]] = [
    (
        "companions",
        re.compile(
            r"\b(companions?|together|along with|with whom|who else|co-?locat\w*|co-?travel\w*|"
            r"shadow|same (tower|place|location)|travel+ing with|moving with|met|meet(ing)?)\b"
        ),
    ),
    ("night", re.compile(r"\b(night|nights|home|sleeps?|sleeping|residence|stays?|staying)\b")),
    ("day", re.compile(r"\b(day ?time|day location|work(place|ing hours)?|office|job)\b")),
    (
        "last",
        re.compile(r"\b(last|latest|current|recent|final)\s+(known\s+)?(location|position|seen|tower|place)\b"
                   r"|\blast seen\b"),
    ),
    (
        "trail",
        re.compile(
            r"\b(locations?|where|whereabouts|map|movements?|moved?|moving|route|trail|track(ing)?|"
            r"travel+ed|path|places?|visited|cell sites?|geo\w*)\b"
            r"|\b(which|what|all)\s+(cell\s+)?towers?\b|\btowers?\s+(used|visited|connected)\b"
        ),
    ),
]

# Phrases we cannot turn into dates: the records are historical, not "now"
RELATIVE_TIME_RE = re.compile(
    r"\b(yesterday|today|tonight|this (week|month)|last (week|month|year|\d+ (days?|hours?))|"
    r"past (week|month|\d+ (days?|hours?)))\b"
)

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"

# (regex, function building a date from the match) — dates are day-first in India
DATE_PATTERNS = [
    (re.compile(r"\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b"),
     lambda m: (int(m[1]), int(m[2]), int(m[3]))),
    (re.compile(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})\b"),
     lambda m: (_year(m[3]), int(m[2]), int(m[1]))),
    (re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?[\s-]+{_MON}[\s,-]+(\d{{4}})\b"),
     lambda m: (int(m[3]), MONTHS[m[2]], int(m[1]))),
    (re.compile(rf"\b{_MON}\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b"),
     lambda m: (int(m[3]), MONTHS[m[1]], int(m[2]))),
]

TIME_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?(?::\d{2})?\s*(am|pm)\b|\b(\d{1,2}):(\d{2})(?::\d{2})?\b")


def _year(text: str) -> int:
    return int(text) + 2000 if len(text) == 2 else int(text)


@dataclass
class LocationIntent:
    mode: str                      # trail | last | night | day | companions
    number: str                    # clean form, see core/numbers.py
    other_numbers: List[str] = field(default_factory=list)
    time_from: Optional[str] = None
    time_to: Optional[str] = None
    note: Optional[str] = None     # shown to the officer, e.g. a date we could not read


def _find_dates(text: str) -> List[Tuple[int, datetime]]:
    """(position, date) of every date in the text, in order."""
    found = []
    taken: List[Tuple[int, int]] = []
    for regex, build in DATE_PATTERNS:
        for m in regex.finditer(text):
            if any(a < m.end() and m.start() < b for a, b in taken):
                continue
            try:
                found.append((m.start(), datetime(*build(m))))
                taken.append((m.start(), m.end()))
            except (ValueError, KeyError):
                continue
    return sorted(found, key=lambda x: x[0])


def _find_times(text: str) -> List[Tuple[int, int]]:
    """(hour, minute) of every clock time in the text, in order."""
    times = []
    for m in TIME_RE.finditer(text):
        if m[3]:  # 10 pm, 10:30am
            hour, minute = int(m[1]) % 12 + (12 if m[3] == "pm" else 0), int(m[2] or 0)
        else:
            hour, minute = int(m[4]), int(m[5])
        if hour < 24 and minute < 60:
            times.append((hour, minute))
    return times


def _time_window(text: str) -> Tuple[Optional[datetime], Optional[datetime], Optional[str]]:
    dates = [d for _, d in _find_dates(text)]
    # Remove dates before looking for times, so 07-07-2026 is not read as a time
    no_dates = text
    for regex, _ in DATE_PATTERNS:
        no_dates = regex.sub(" ", no_dates)
    times = _find_times(no_dates)

    if len(dates) >= 2:
        start, end = dates[0], dates[1]
        start = start.replace(hour=times[0][0], minute=times[0][1]) if times else start
        end = (end.replace(hour=times[1][0], minute=times[1][1]) if len(times) >= 2
               else end.replace(hour=23, minute=59, second=59))
        return start, end, None
    if len(dates) == 1:
        day = dates[0]
        if len(times) >= 2:
            start = day.replace(hour=times[0][0], minute=times[0][1])
            end = day.replace(hour=times[1][0], minute=times[1][1])
            if end <= start:  # 10 pm to 2 am: ends the next day
                end += timedelta(days=1)
            return start, end, None
        if len(times) == 1:
            at = day.replace(hour=times[0][0], minute=times[0][1])
            return at - timedelta(hours=1), at + timedelta(hours=1), "Showing 1 hour either side of the time asked."
        return day, day.replace(hour=23, minute=59, second=59), None
    if RELATIVE_TIME_RE.search(text):
        return None, None, ("Relative dates such as 'yesterday' or 'last week' are not applied: "
                            "showing all dates. Set From/To on the map to narrow it.")
    return None, None, None


def detect_location_intent(prompt: str) -> Optional[LocationIntent]:
    text = " ".join(prompt.lower().split())
    numbers = list(dict.fromkeys(re.sub(r"\D", "", n) for n in NUMBER_RE.findall(text)))
    if not numbers:
        return None
    mode = next((name for name, regex in MODE_PATTERNS if regex.search(text)), None)
    if mode is None:
        return None
    start, end, note = _time_window(text)
    fmt = "%Y-%m-%d %H:%M:%S"
    return LocationIntent(
        mode=mode,
        number=numbers[0],
        other_numbers=numbers[1:],
        time_from=start.strftime(fmt) if start else None,
        time_to=end.strftime(fmt) if end else None,
        note=note,
    )
