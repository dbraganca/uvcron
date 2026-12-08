"""Cron expressions: validate them, and convert them to UTC, launchd entries and run times.

Only the syntax both cron and GitHub Actions accept.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from uvcron.errors import UvcronError

FIELDS = (
    ("minute", 0, 59),
    ("hour", 0, 23),
    ("day of month", 1, 31),
    ("month", 1, 12),
    ("day of week", 0, 6),
)


def validate_cron(expr: object) -> UvcronError | None:
    """Return an error for an invalid 5-field cron expression, or None if it is valid."""
    if not isinstance(expr, str):
        return _error(f"schedule must be a string, got {expr!r}.")
    if expr.startswith("@"):
        return _error(
            f"schedule {expr!r} uses a shortcut, which GitHub Actions does not accept.",
            'write the five fields, e.g. "0 0 * * *" for @daily',
        )
    parts = expr.split()
    if len(parts) != 5:
        return _error(f"schedule {expr!r} is not a 5-field cron expression.")
    for part, (name, low, high) in zip(parts, FIELDS, strict=True):
        problem = _field_problem(part, low, high)
        if problem:
            fix = f"use numbers {low}-{high} with *, ',', '-' and '/' in the {name} field"
            if name == "day of week" and part == "7":
                fix = "use 0 for Sunday"
            return _error(f"schedule {expr!r}: {name} field {part!r} {problem}.", fix)
    return None


def _field_problem(part: str, low: int, high: int) -> str | None:
    for item in part.split(","):
        base, slash, step = item.partition("/")
        if slash:
            if not step.isdigit() or int(step) < 1:
                return f"has an invalid step {step!r}"
            if int(step) > high:
                return f"has a step {step} larger than {high}"
        if base == "*":
            continue
        start, dash, end = base.partition("-")
        bounds = [start, end] if dash else [start]
        if not all(b.isdigit() for b in bounds):
            return "is not a number, range or *"
        numbers = [int(b) for b in bounds]
        if any(n < low or n > high for n in numbers):
            return f"is outside {low}-{high}"
        if dash and numbers[0] > numbers[1]:
            return "has a range that runs backwards"
    return None


def _error(
    message: str, fix: str = 'use five fields, e.g. schedule = "0 9 * * 1-5"'
) -> UvcronError:
    return UvcronError("invalid_schedule", message, fix)


def to_utc(expr: str, offset_minutes: int) -> list[str]:
    """Rewrite a valid local cron expression as UTC cron lines for a fixed UTC offset.

    Returns one line per distinct (minute, day shift). Raises for schedules that can't be
    shifted exactly: hour steps, a minute range with a non-whole-hour offset, or a day of
    month that would move across midnight.
    """
    if offset_minutes == 0:
        return [expr]
    minute, hour, dom, month, dow = expr.split()
    whole_hours = offset_minutes % 60 == 0
    if whole_hours and hour == "*":
        return [expr]
    if "/" in hour or "*" in hour:
        raise _unsupported(expr, "the hour field has a step or *")
    if not whole_hours and not minute.isdigit():
        raise _unsupported(expr, "the offset is not whole hours and the minute is not one number")

    local_minute = int(minute) if minute.isdigit() else 0
    groups: dict[tuple[int, int], list[int]] = {}
    for h in _values(hour, 0, 23):
        total = h * 60 + local_minute - offset_minutes
        day_shift, utc = divmod(total, 1440)
        groups.setdefault((day_shift, utc % 60), []).append(utc // 60)

    lines = []
    for (day_shift, utc_minute), hours in sorted(groups.items()):
        out_minute = minute if whole_hours else str(utc_minute)
        out_dom, out_dow = dom, dow
        if day_shift:
            if dom != "*":
                raise _unsupported(expr, "a day of month would move across midnight")
            if dow != "*":
                if "/" in dow or "*" in dow:
                    raise _unsupported(expr, "the day of week has a step")
                out_dow = _compress(sorted({(d + day_shift) % 7 for d in _values(dow, 0, 6)}))
        lines.append(f"{out_minute} {_compress(sorted(hours))} {out_dom} {month} {out_dow}")
    return lines


def _compress(values: list[int]) -> str:
    """[1, 2, 3, 5] -> '1-3,5'."""
    parts: list[str] = []
    i = 0
    while i < len(values):
        j = i
        while j + 1 < len(values) and values[j + 1] == values[j] + 1:
            j += 1
        parts.append(str(values[i]) if i == j else f"{values[i]}-{values[j]}")
        i = j + 1
    return ",".join(parts)


def _unsupported(expr: str, why: str) -> UvcronError:
    return UvcronError(
        "schedule_not_convertible",
        f"schedule {expr!r} can't be converted to UTC exactly: {why}.",
        'write the schedule in UTC and set timezone = "UTC"',
    )


# launchd's StartCalendarInterval keys, in cron field order.
_CALENDAR_KEYS = ("Minute", "Hour", "Day", "Month", "Weekday")


def to_calendar(expr: str) -> list[dict[str, int]]:
    """Rewrite a valid cron expression as launchd StartCalendarInterval entries.

    launchd fires when every key in one entry matches, and an absent key matches anything,
    so a cron expression becomes the product of its restricted fields. When cron takes a
    day matching either day field, those become two sets of entries.
    """
    parts = expr.split()
    values = [
        None if (v := _values(part, low, high)) == list(range(low, high + 1)) else v
        for part, (_, low, high) in zip(parts, FIELDS, strict=True)
    ]
    minute, hour, dom, month, dow = values
    if not _either_day(parts):
        return _product(values)
    if dom is None or dow is None:  # either day field, and one of them is every day
        return _product([minute, hour, None, month, None])
    return _product([minute, hour, dom, month, None]) + _product([minute, hour, None, month, dow])


def _either_day(parts: list[str]) -> bool:
    """Cron's rule: when neither day field starts with *, a day matching either one counts;
    otherwise a day must match both."""
    return not parts[2].startswith("*") and not parts[4].startswith("*")


def _values(part: str, low: int, high: int) -> list[int]:
    """The numbers a cron field matches, sorted."""
    found: set[int] = set()
    for item in part.split(","):
        base, _, step = item.partition("/")
        if base == "*":
            start, end = low, high
        else:
            first, dash, last = base.partition("-")
            start = int(first)
            end = int(last) if dash else (high if step else start)
        found.update(range(start, end + 1, int(step or 1)))
    return sorted(found)


def _product(values: list[list[int] | None]) -> list[dict[str, int]]:
    entries: list[dict[str, int]] = [{}]
    for key, vals in zip(_CALENDAR_KEYS, values, strict=True):
        if vals is not None:
            entries = [{**e, key: v} for e in entries for v in vals]
    return entries


def next_run(expr: str, after: datetime) -> datetime | None:
    """The first time after `after` that a valid cron expression matches, in after's zone.

    Walks day by day for up to five years (enough for Feb 29), so it never loops forever.
    """
    parts = expr.split()
    minute, hour, dom, month, dow = (
        _values(part, low, high) for part, (_, low, high) in zip(parts, FIELDS, strict=True)
    )
    either = _either_day(parts)
    start = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
    day = start.date()
    for _ in range(5 * 366):
        by_dom, by_dow = day.day in dom, (day.weekday() + 1) % 7 in dow
        if day.month in month and ((by_dom or by_dow) if either else (by_dom and by_dow)):
            for h in hour:
                for m in minute:
                    when = datetime(day.year, day.month, day.day, h, m, tzinfo=after.tzinfo)
                    if when >= start:
                        return when
        day += timedelta(days=1)
    return None


def utc_offsets(zone: str) -> tuple[int, int]:
    """The zone's UTC offsets in minutes on Jan 15 and Jul 15: equal when it has no DST."""
    year = datetime.now(UTC).year
    jan, jul = (datetime(year, m, 15, 12, tzinfo=ZoneInfo(zone)).utcoffset() for m in (1, 7))
    return int(jan.total_seconds() // 60), int(jul.total_seconds() // 60)


def standard_offset(zone: str | None) -> int:
    """The zone's standard-time UTC offset in minutes: what GitHub cron lines are written in."""
    return min(utc_offsets(zone)) if zone and zone != "UTC" else 0
