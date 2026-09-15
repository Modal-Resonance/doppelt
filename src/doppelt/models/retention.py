from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from dateutil.relativedelta import relativedelta

UNIT_ALIASES = {
    "second": "second",
    "seconds": "second",
    "minute": "minute",
    "minutes": "minute",
    "hour": "hour",
    "hours": "hour",
    "day": "day",
    "days": "day",
    "week": "week",
    "weeks": "week",
    "month": "month",
    "months": "month",
    "year": "year",
    "years": "year",
}

_RETENTION_PATTERN = re.compile(
    r"^\s*(?P<amount>\d+)\s+(?P<unit>[a-zA-Z]+)\s+after\s+(?P<column>\S+)\s*$"
)


def parse_duration(raw_amount: str, raw_unit: str) -> relativedelta:
    """Parse the `<n> <unit>` part of a duration, such as `"90"` and `"days"`.

    Months and years are calendar units, so a duration of one month is 28 to 31 days depending on
    the date it is applied to.

    Args:
        raw_amount: The `<n>` part, a positive integer.
        raw_unit: The `<unit>` part, singular or plural and in any case, for example `"Days"`.

    Returns:
        The duration.

    Raises:
        ValueError: `raw_amount` isn't a positive integer or `raw_unit` is unknown. The message
            lists the allowed units.
    """
    amount = int(raw_amount)
    if amount <= 0:
        raise ValueError("<n> must be a positive integer")

    unit = UNIT_ALIASES.get(raw_unit.lower())
    if unit is None:
        allowed = ", ".join(dict.fromkeys(UNIT_ALIASES.values()))
        raise ValueError(f"unknown unit {raw_unit!r} (expected one of: {allowed})")

    # `relativedelta` takes each unit as its own keyword argument, such as `days=`. The arguments
    # are typed as `Any` because a type checker can't match keywords built from a string.
    duration_arguments: dict[str, Any] = {f"{unit}s": amount}
    return relativedelta(**duration_arguments)


@dataclass(frozen=True)
class RetentionRule:
    """A parsed `"<n> <unit> after <column>"` retention rule.

    Attributes:
        duration_description: The `"<n> <unit>"` part of the rule, for display. The unit is kept
            as written, for example `"1 days"` stays `"1 days"`.
        duration_delta: How long after the value of `column` a row becomes due.
        column: The name of the column holding the instant the duration counts from.
    """

    duration_description: str
    duration_delta: relativedelta
    column: str

    @classmethod
    def parse(cls, raw: str) -> RetentionRule:
        """Parse a retention rule.

        Args:
            raw: A rule of the form `"<n> <unit> after <column>"`, for example
                `"90 days after created_at"`.

        Returns:
            The parsed rule.

        Raises:
            ValueError: `raw` doesn't follow that form, `<n>` isn't positive, or `<unit>` is
                unknown.
        """
        match = _RETENTION_PATTERN.match(raw)
        if not match:
            raise ValueError(
                f'invalid retention rule {raw!r}: expected "<n> <unit> after <column>"'
            )

        try:
            duration_delta = parse_duration(match.group("amount"), match.group("unit"))
        except ValueError as error:
            raise ValueError(f"invalid retention rule {raw!r}: {error}") from error

        return cls(
            duration_description=f"{match.group('amount')} {match.group('unit')}",
            duration_delta=duration_delta,
            column=match.group("column"),
        )

    def cutoff(
        self, column_is_timezone_aware: bool, now: datetime, policy_timezone: str | None
    ) -> datetime:
        """Compute the instant before which this rule's rows are due.

        Args:
            column_is_timezone_aware: Whether `self.column` carries its own timezone in the
                database.
            now: The current instant, timezone-aware.
            policy_timezone: The timezone the values of a column without timezone info are in.
                It is ignored when the column is timezone-aware.

        Returns:
            The cutoff instant. It is timezone-aware exactly when the column is, so it can be
            compared against the column's values directly.

        Raises:
            ValueError: The column has no timezone info and `policy_timezone` is `None`, so there
                is no way to know which wall clock its values are in.
        """
        if column_is_timezone_aware:
            return now - self.duration_delta

        if policy_timezone is None:
            raise ValueError(
                f"column {self.column!r} has no timezone info in the database and the policy "
                "has no `timezone` set"
            )

        # The column's values are wall-clock times in the policy's timezone. Subtracting on that
        # wall clock makes a day across a DST transition last 23 or 25 hours, as it does for the
        # people reading those values. The result then drops its timezone to match the column.
        wall_clock_now = now.astimezone(ZoneInfo(policy_timezone))
        return (wall_clock_now - self.duration_delta).replace(tzinfo=None)
