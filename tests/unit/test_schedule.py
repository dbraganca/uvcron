from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from uvcron.schedule import next_run, to_calendar, validate_cron


@pytest.mark.parametrize(
    "expr", ["0 9 * * 1-5", "*/15 * * * *", "0 0,12 1 1-6/2 0", "59 23 31 12 6", "5/10 * * * *"]
)
def test_valid(expr):
    assert validate_cron(expr) is None


@pytest.mark.parametrize(
    ("expr", "fragment"),
    [
        ("every friday", "5-field"),
        ("0 9 * *", "5-field"),
        ("60 * * * *", "minute field '60' is outside 0-59"),
        ("0 24 * * *", "hour"),
        ("0 0 0 * *", "day of month"),
        ("0 0 * 13 *", "month"),
        ("0 9 * * 5-1", "runs backwards"),
        ("*/0 * * * *", "invalid step"),
        ("0 9 * * FRI", "not a number"),
        ("0 9 1,,2 * *", "not a number"),
    ],
)
def test_invalid(expr, fragment):
    err = validate_cron(expr)
    assert err is not None and err.code == "invalid_schedule"
    assert fragment in err.message


def test_shortcut_names_the_fields():
    err = validate_cron("@daily")
    assert err is not None and '"0 0 * * *"' in err.fix


def test_sunday_as_7():
    err = validate_cron("0 9 * * 7")
    assert err is not None and err.fix == "use 0 for Sunday"


def test_not_a_string():
    assert validate_cron(5).code == "invalid_schedule"


@pytest.mark.parametrize(
    ("cron", "expected"),
    [
        ("0 16 * * 5", "2026-11-20 16:00"),  # next Friday
        ("50 12 * * *", "2026-11-19 12:50"),  # today's slot has just passed
        ("*/15 * * * *", "2026-11-18 13:00"),
        ("0 9 1 * 1", "2026-11-23 09:00"),  # day of month OR day of week
        ("0 0 29 2 *", "2028-02-29 00:00"),
    ],
)
def test_next_run(cron, expected):
    after = datetime(2026, 11, 18, 12, 50, 30, tzinfo=ZoneInfo("Europe/Lisbon"))
    assert next_run(cron, after).strftime("%Y-%m-%d %H:%M") == expected


def test_to_calendar_and_next_run_share_crons_day_rule():
    # Both day fields restricted: either one matches, and 0-6 is every day.
    assert to_calendar("0 9 1 * 0-6") == [{"Minute": 0, "Hour": 9}]
    after = datetime(2026, 7, 1, 10, tzinfo=ZoneInfo("UTC"))
    assert next_run("0 9 1 * 0-6", after) == datetime(2026, 7, 2, 9, tzinfo=ZoneInfo("UTC"))
    # A day field starting with * means a day must match both.
    days = [{"Minute": 0, "Hour": 9, "Day": d, "Weekday": 1} for d in (1, 11, 21, 31)]
    assert to_calendar("0 9 */10 * 1") == days
    assert next_run("0 9 */10 * 1", after) == datetime(2026, 8, 31, 9, tzinfo=ZoneInfo("UTC"))
