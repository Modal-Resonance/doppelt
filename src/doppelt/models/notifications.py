from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime

from dateutil.relativedelta import relativedelta

from doppelt.models.retention import parse_duration

_WHEN_PATTERN = re.compile(r"^\s*(?P<amount>\d+)\s+(?P<unit>[a-zA-Z]+)\s+before\s*$")


@dataclass(frozen=True)
class NotificationTiming:
    """How far ahead of the due rows a policy's notification looks.

    A notification always counts the rows that are due. With a lead time, it also counts the rows
    that become due within that lead time.

    Attributes:
        description: The configured `notification.when` text, for example `"1 day before"`.
            It is kept as written, for display.
        lead_delta: The lead time. It is zero for `"at time of event"`.
    """

    description: str
    lead_delta: relativedelta

    @classmethod
    def parse(cls, raw: str) -> NotificationTiming:
        """Parse a `notification.when` value.

        Args:
            raw: Either `"at time of event"` or `"<n> <unit> before"`, for example
                `"2 days before"`.

        Returns:
            The parsed timing.

        Raises:
            ValueError: `raw` follows neither form, `<n>` isn't positive, or `<unit>` is unknown.
        """
        if raw.strip() == "at time of event":
            return NotificationTiming(description="at time of event", lead_delta=relativedelta())

        match = _WHEN_PATTERN.match(raw)
        if not match:
            raise ValueError(
                f'invalid notification `when` {raw!r}: expected "at time of event" or '
                '"<n> <unit> before"'
            )

        try:
            lead_delta = parse_duration(match.group("amount"), match.group("unit"))
        except ValueError as error:
            raise ValueError(f"invalid notification `when` {raw!r}: {error}") from error

        return NotificationTiming(description=raw.strip(), lead_delta=lead_delta)


@dataclass(frozen=True)
class Notification:
    """A report of how many rows of a policy's table are due.

    Attributes:
        table: The table of the policy that sent the notification.
        due_count: The number of rows that are due, plus the rows that become due within the
            notification's lead time.
        timing: The configured `notification.when`, for example `"1 day before"`.
        dry_run: Whether the policy runs as a dry run, so its action doesn't change any rows.
        timestamp: When the notification was sent.
    """

    table: str
    due_count: int
    timing: str
    dry_run: bool
    timestamp: datetime

    def to_line(self) -> str:
        """Render the notification as a single line of `key=value` pairs, for humans to read."""
        # Booleans are written as in the JSON form, `true` or `false`.
        pairs = " ".join(
            f"{key}={str(value).lower() if isinstance(value, bool) else value}"
            for key, value in self._rendered_fields()
        )
        return f"[notification] {pairs}"

    def to_json(self) -> str:
        """Render the notification as a JSON object with the same keys as `to_line`."""
        return json.dumps(dict(self._rendered_fields()))

    def _rendered_fields(self) -> list[tuple[str, object]]:
        """List the notification's fields as key and value pairs, in the order they're rendered.
        The timestamp is in ISO 8601 format."""
        return [
            ("table", self.table),
            ("due_count", self.due_count),
            ("timing", self.timing),
            ("dry_run", self.dry_run),
            ("timestamp", self.timestamp.isoformat()),
        ]
