from __future__ import annotations

from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

import yaml

from tests.conftest import invoke


def _sqlite_url(tmp_path: Path) -> str:
    return f"sqlite:///{tmp_path / 'db.sqlite'}"


def _seed_table(url: str, table: str, rows: list[tuple[int, str]]) -> None:
    import sqlalchemy as sa

    engine = sa.create_engine(url)
    with engine.begin() as conn:
        conn.exec_driver_sql(f"CREATE TABLE {table} (id INTEGER, created_at TIMESTAMP)")
        for row_id, created_at in rows:
            conn.exec_driver_sql(
                f"INSERT INTO {table} (id, created_at) VALUES ({row_id}, '{created_at}')"
            )


OLD = "2020-01-01 00:00:00"
NEW = "2037-01-01 00:00:00"


def test_notification_only_policy_never_touches_rows(tmp_path: Path) -> None:
    url = _sqlite_url(tmp_path)
    table = "audit_log"
    _seed_table(url, table, [(1, OLD), (2, OLD), (3, NEW)])

    config = {
        "policies": [
            {
                "table": table,
                "connection": {"url": url},
                "retention": "7 days after created_at",
                "timezone": "UTC",
                "notification": {"channel": {"type": "stdout"}},
            }
        ]
    }
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.safe_dump(config))

    result = invoke(["execute", "--config", str(config_path)])

    assert result.exit_code == 0
    assert "Due rows" in result.output
    assert "2" in result.output
    assert f"table={table}" in result.output
    assert "due_count=2" in result.output
    assert "dry_run=false" in result.output

    import sqlalchemy as sa

    engine = sa.create_engine(url)
    with engine.connect() as conn:
        count = conn.execute(sa.text(f"SELECT count(*) FROM {table}")).scalar_one()
    assert count == 3  # never touched


def test_notification_only_policy_reports_on_dry_run_too(tmp_path: Path) -> None:
    url = _sqlite_url(tmp_path)
    table = "audit_log"
    _seed_table(url, table, [(1, OLD)])

    config = {
        "policies": [
            {
                "table": table,
                "connection": {"url": url},
                "retention": "7 days after created_at",
                "timezone": "UTC",
                "notification": {"channel": {"type": "stdout"}},
            }
        ]
    }
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.safe_dump(config))

    result = invoke(["execute", "--dry-run", "--config", str(config_path)])

    assert result.exit_code == 0
    assert "dry_run=true" in result.output


def test_failing_webhook_notification_does_not_block_delete_row(tmp_path: Path) -> None:
    url = _sqlite_url(tmp_path)
    table = "audit_log"
    _seed_table(url, table, [(1, OLD), (2, NEW)])

    config = {
        "policies": [
            {
                "table": table,
                "connection": {"url": url},
                "retention": "7 days after created_at",
                "timezone": "UTC",
                "delete_row": True,
                "notification": {
                    "channel": {"type": "webhook", "url": "http://example.invalid/notify"}
                },
            }
        ]
    }
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.safe_dump(config))

    with patch(
        "doppelt.infra.notifier.urllib.request.urlopen", side_effect=URLError("connection refused")
    ):
        result = invoke(["execute", "--config", str(config_path)])

    assert result.exit_code == 0  # the failing notification never fails the run
    assert "Warning: notification failed for policy on table 'audit_log'" in result.output

    import sqlalchemy as sa

    engine = sa.create_engine(url)
    with engine.connect() as conn:
        count = conn.execute(sa.text(f"SELECT count(*) FROM {table}")).scalar_one()
    assert count == 1  # delete_row still ran despite the notification failure


def test_notification_lead_time_includes_soon_to_be_due_rows(tmp_path: Path) -> None:
    url = _sqlite_url(tmp_path)
    table = "audit_log"
    from datetime import UTC, datetime, timedelta

    almost_due = (datetime.now(UTC) - timedelta(days=6, hours=23)).strftime("%Y-%m-%d %H:%M:%S")
    not_due = (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
    _seed_table(url, table, [(1, almost_due), (2, not_due)])

    config = {
        "policies": [
            {
                "table": table,
                "connection": {"url": url},
                "retention": "7 days after created_at",
                "timezone": "UTC",
                "notification": {"channel": {"type": "stdout"}, "when": "1 day before"},
            }
        ]
    }
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.safe_dump(config))

    result = invoke(["execute", "--config", str(config_path)])

    assert result.exit_code == 0
    assert "due_count=1" in result.output
    assert "timing=1 day before" in result.output
