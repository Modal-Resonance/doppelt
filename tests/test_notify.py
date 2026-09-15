from __future__ import annotations

import json
from datetime import UTC, datetime
from unittest.mock import patch
from urllib.error import URLError

import pytest
from dateutil.relativedelta import relativedelta

from doppelt.infra.notifier import Notifier, StdoutNotifier, WebhookNotifier
from doppelt.models.config import StdoutChannelConfig, WebhookChannelConfig
from doppelt.models.notifications import Notification, NotificationTiming

NOTIFICATION = Notification(
    table="user_sessions",
    due_count=142,
    timing="1 day before",
    dry_run=False,
    timestamp=datetime(2026, 9, 15, 10, 30, tzinfo=UTC),
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("at time of event", NotificationTiming("at time of event", relativedelta())),
        (
            "1 day before",
            NotificationTiming(description="1 day before", lead_delta=relativedelta(days=1)),
        ),
        (
            "2 hours before",
            NotificationTiming(description="2 hours before", lead_delta=relativedelta(hours=2)),
        ),
        (
            "90 days before",
            NotificationTiming(description="90 days before", lead_delta=relativedelta(days=90)),
        ),
    ],
)
def test_parses_valid_when_values(raw: str, expected: NotificationTiming) -> None:
    assert NotificationTiming.parse(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "1 day after created_at",  # wrong grammar (retention, not notification)
        "day before",  # missing amount
        "1 fortnight before",  # unknown unit
        "0 days before",  # zero is not positive
        "-1 days before",
        "",
    ],
)
def test_rejects_invalid_when_values(raw: str) -> None:
    with pytest.raises(ValueError):
        NotificationTiming.parse(raw)


def test_description_of_at_time_of_event() -> None:
    assert NotificationTiming.parse("at time of event").description == "at time of event"


def test_description_of_lead_time() -> None:
    assert NotificationTiming.parse("1 day before").description == "1 day before"
    assert NotificationTiming.parse("2 days before").description == "2 days before"


def test_lead_delta_is_zero_for_at_time_of_event() -> None:
    now = datetime(2026, 1, 10, tzinfo=UTC)
    timing = NotificationTiming.parse("at time of event")
    assert now + timing.lead_delta == now


def test_lead_delta_shifts_forward() -> None:
    now = datetime(2026, 1, 10, tzinfo=UTC)
    timing = NotificationTiming.parse("1 day before")
    assert now + timing.lead_delta == datetime(2026, 1, 11, tzinfo=UTC)


def test_webhook_channel_without_url_is_rejected() -> None:
    with pytest.raises(ValueError, match=r"url\n  Field required"):
        # The missing `url` is what this test checks, so the type checker's error is expected.
        WebhookChannelConfig(type="webhook")  # type: ignore[call-arg]


def test_for_channel_builds_stdout_notifier() -> None:
    assert Notifier.for_channel(StdoutChannelConfig(type="stdout")) == StdoutNotifier()


def test_for_channel_builds_webhook_notifier() -> None:
    channel_config = WebhookChannelConfig(
        type="webhook", url="http://example.invalid/notify", timeout=10
    )

    assert Notifier.for_channel(channel_config) == WebhookNotifier(
        url="http://example.invalid/notify", timeout=10
    )


def test_stdout_notifier_prints_expected_line(capsys: pytest.CaptureFixture[str]) -> None:
    StdoutNotifier().send(NOTIFICATION)

    assert capsys.readouterr().out == (
        "[notification] table=user_sessions due_count=142 timing=1 day before "
        "dry_run=false timestamp=2026-09-15T10:30:00+00:00\n"
    )


def test_webhook_notifier_posts_json_payload() -> None:
    notifier = WebhookNotifier(url="http://example.invalid/notify", timeout=10)

    with patch("doppelt.infra.notifier.urllib.request.urlopen") as mock_urlopen:
        notifier.send(NOTIFICATION)

    request = mock_urlopen.call_args.args[0]
    assert request.full_url == "http://example.invalid/notify"
    assert request.get_header("Content-type") == "application/json"
    assert json.loads(request.data) == {
        "table": "user_sessions",
        "due_count": 142,
        "timing": "1 day before",
        "dry_run": False,
        "timestamp": "2026-09-15T10:30:00+00:00",
    }
    assert mock_urlopen.call_args.kwargs["timeout"] == 10


def test_webhook_notifier_failure_propagates() -> None:
    notifier = WebhookNotifier(url="http://example.invalid/notify", timeout=10)

    with (
        patch(
            "doppelt.infra.notifier.urllib.request.urlopen",
            side_effect=URLError("connection refused"),
        ),
        pytest.raises(URLError),
    ):
        notifier.send(NOTIFICATION)
