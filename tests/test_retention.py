from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from dateutil.relativedelta import relativedelta

from doppelt.models.retention import RetentionRule


@pytest.mark.parametrize(
    ("raw", "duration_description", "duration_delta"),
    [
        ("90 days after created_at", "90 days", relativedelta(days=90)),
        ("1 day after created_at", "1 day", relativedelta(days=1)),
        ("6 months after created_at", "6 months", relativedelta(months=6)),
        ("1 year after created_at", "1 year", relativedelta(years=1)),
        ("30 seconds after created_at", "30 seconds", relativedelta(seconds=30)),
        ("5 minutes after created_at", "5 minutes", relativedelta(minutes=5)),
        ("2 hours after created_at", "2 hours", relativedelta(hours=2)),
        ("3 weeks after created_at", "3 weeks", relativedelta(weeks=3)),
    ],
)
def test_parses_valid_retention_rules(
    raw: str, duration_description: str, duration_delta: relativedelta
) -> None:
    rule = RetentionRule.parse(raw)
    assert rule.duration_description == duration_description
    assert rule.duration_delta == duration_delta
    assert rule.column == "created_at"


@pytest.mark.parametrize(
    "raw",
    [
        "90 days created_at",  # missing "after"
        "days after created_at",  # missing amount
        "90 fortnights after created_at",  # unknown unit
        "-1 days after created_at",  # negative amount doesn't even match the grammar
        "0 days after created_at",  # zero is not positive
        "90 days after",  # missing column
        "",
    ],
)
def test_rejects_invalid_retention_rules(raw: str) -> None:
    with pytest.raises(ValueError):
        RetentionRule.parse(raw)


def test_calendar_month_handles_variable_month_length() -> None:
    rule = RetentionRule.parse("1 month after created_at")
    now = datetime(2024, 3, 31, tzinfo=UTC)
    cutoff = rule.cutoff(column_is_timezone_aware=True, now=now, policy_timezone=None)
    # dateutil's relativedelta clamps to the shorter month rather than overflowing.
    assert cutoff == datetime(2024, 2, 29, tzinfo=UTC)  # 2024 is a leap year


def test_dst_fall_back_transition_yields_25_hour_wall_clock_day() -> None:
    """ "1 day after <column>" in a DST-observing zone spans a variable absolute duration."""
    rule = RetentionRule.parse("1 day after created_at")
    # 2024-11-03 02:00 America/New_York is when clocks fall back (DST -> EST); 00:30 on both
    # days straddles that transition (Nov 3 is in EDT, Nov 4 is in EST).
    now = datetime(2024, 11, 4, 0, 30, tzinfo=ZoneInfo("America/New_York"))
    naive_cutoff = rule.cutoff(
        column_is_timezone_aware=False, now=now, policy_timezone="America/New_York"
    )

    assert naive_cutoff.tzinfo is None
    cutoff = naive_cutoff.replace(tzinfo=ZoneInfo("America/New_York"))
    assert cutoff == datetime(2024, 11, 3, 0, 30, tzinfo=ZoneInfo("America/New_York"))
    # Wall clock moved back exactly 1 day, but the fall-back transition means 25 hours elapsed
    # in absolute terms. Note: subtracting the two datetimes directly (`now - cutoff`) would
    # silently give the wrong answer here — CPython's aware-datetime subtraction takes a fast
    # path that ignores utcoffset() whenever both operands share the same `tzinfo` *object*
    # (which they do, since `ZoneInfo` caches one instance per key), so it must go through
    # an explicit, independent UTC conversion for each side instead.
    elapsed = now.astimezone(UTC) - cutoff.astimezone(UTC)
    assert elapsed.total_seconds() == 25 * 3600


def test_same_subtraction_in_utc_is_exactly_24_hours() -> None:
    rule = RetentionRule.parse("1 day after created_at")
    now = datetime(2024, 11, 4, 12, 0, tzinfo=UTC)
    cutoff = rule.cutoff(column_is_timezone_aware=True, now=now, policy_timezone=None)
    assert (now - cutoff).total_seconds() == 24 * 3600
