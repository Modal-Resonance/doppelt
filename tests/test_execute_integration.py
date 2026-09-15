from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa
import yaml

from tests.conftest import ALL_PROVIDERS, invoke
from tests.providers import DatabaseProvider


def _write_config(
    tmp_path: Path, provider: DatabaseProvider, table: str, extra_policy: dict | None = None
) -> Path:
    policy = {
        "table": table,
        "connection": {"url": provider.connection_config().url},
        "retention": "90 days after created_at",
        "timezone": "UTC",
        "delete_row": True,
    }
    if extra_policy:
        policy.update(extra_policy)
    config = {"policies": [policy]}
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(config))
    return path


def _seed_table(provider: DatabaseProvider, table: str, rows: list[tuple[int, str]]) -> None:
    provider.execute(f"CREATE TABLE {table} (id INTEGER, created_at TIMESTAMP)")
    for row_id, created_at in rows:
        provider.execute(f"INSERT INTO {table} (id, created_at) VALUES ({row_id}, '{created_at}')")


OLD = "2020-01-01 00:00:00"  # more than 90 days before "now" for the foreseeable future
# Not "never due" in absolute terms, but far enough out to never be due for decades — MySQL's
# TIMESTAMP column type only supports values up to 2038-01-19.
NEW = "2037-01-01 00:00:00"


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_dry_run_reports_correct_due_count_without_deleting(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    _seed_table(db, table, [(1, OLD), (2, OLD), (3, NEW)])
    config_path = _write_config(tmp_path, db, table)

    result = invoke(["execute", "--dry-run", "--config", str(config_path)])

    assert result.exit_code == 0
    assert "Due rows" in result.output
    assert "2" in result.output
    assert db.count_rows(table) == 3  # dry-run must never delete


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_execute_without_dry_run_deletes_due_rows(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    _seed_table(db, table, [(1, OLD), (2, OLD), (3, NEW)])
    config_path = _write_config(tmp_path, db, table)

    result = invoke(["execute", "--config", str(config_path)])

    assert result.exit_code == 0
    assert db.count_rows(table) == 1


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_rows_n_returns_up_to_n_rows(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    _seed_table(db, table, [(i, OLD) for i in range(1, 8)])
    config_path = _write_config(tmp_path, db, table)

    result = invoke(["execute", "--dry-run", "--rows", "5", "--config", str(config_path)])

    assert result.exit_code == 0
    assert "Due rows" in result.output
    assert "7" in result.output  # the count is unaffected by the row-fetch limit
    for row_id in range(1, 6):
        assert str(row_id) in result.output


def test_rows_flag_with_no_value_is_rejected(tmp_path: Path) -> None:
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.safe_dump({"policies": []}))

    result = invoke(["execute", "--dry-run", "--rows", "--config", str(config_path)])

    assert result.exit_code != 0


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_rows_zero_limit_still_reports_correct_count(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    _seed_table(db, table, [(1, OLD), (2, OLD)])
    config_path = _write_config(tmp_path, db, table)

    result = invoke(["execute", "--dry-run", "--rows", "0", "--config", str(config_path)])

    assert result.exit_code == 0
    assert "2" in result.output
    assert "no rows in range" in result.output


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_rows_offset_past_end_returns_zero_rows_no_error(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    _seed_table(db, table, [(1, OLD), (2, OLD)])
    config_path = _write_config(tmp_path, db, table)

    result = invoke(["execute", "--dry-run", "--rows", "1000,5", "--config", str(config_path)])

    assert result.exit_code == 0
    assert "2" in result.output
    assert "no rows in range" in result.output


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_table_filter_restricts_to_named_tables(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table_a = unique_table_name
    table_b = f"{unique_table_name}_b"
    _seed_table(db, table_a, [(1, OLD)])
    _seed_table(db, table_b, [(1, OLD)])

    config = {
        "policies": [
            {
                "table": table_a,
                "connection": {"url": db.connection_config().url},
                "retention": "90 days after created_at",
                "timezone": "UTC",
                "delete_row": True,
            },
            {
                "table": table_b,
                "connection": {"url": db.connection_config().url},
                "retention": "90 days after created_at",
                "timezone": "UTC",
                "delete_row": True,
            },
        ]
    }
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.safe_dump(config))

    result = invoke(["execute", "--dry-run", "--table", table_a, "--config", str(config_path)])

    assert result.exit_code == 0
    assert table_a in result.output
    assert table_b not in result.output


def test_table_filter_rejects_unknown_table_names(tmp_path: Path) -> None:
    config = {
        "policies": [
            {
                "table": "known_table",
                "connection": {"url": "sqlite:///:memory:"},
                "retention": "90 days after created_at",
                "timezone": "UTC",
                "delete_row": True,
            },
        ]
    }
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.safe_dump(config))

    result = invoke(
        ["execute", "--dry-run", "--table", "no_such_table", "--config", str(config_path)]
    )

    assert result.exit_code != 0
    assert "no_such_table" in result.output


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_missing_timezone_on_naive_column_is_a_per_policy_error(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    _seed_table(db, table, [(1, OLD)])
    config_path = _write_config(tmp_path, db, table, extra_policy={"timezone": None})

    result = invoke(["execute", "--dry-run", "--config", str(config_path)])

    assert result.exit_code == 1
    assert "timezone" in result.output.lower()


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_one_bad_policy_does_not_abort_the_rest_of_the_run(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    good_table = unique_table_name
    bad_table = f"{unique_table_name}_missing"
    _seed_table(db, good_table, [(1, OLD)])

    config = {
        "policies": [
            {
                "table": bad_table,  # does not exist
                "connection": {"url": db.connection_config().url},
                "retention": "90 days after created_at",
                "timezone": "UTC",
                "delete_row": True,
            },
            {
                "table": good_table,
                "connection": {"url": db.connection_config().url},
                "retention": "90 days after created_at",
                "timezone": "UTC",
                "delete_row": True,
            },
        ]
    }
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.safe_dump(config))

    result = invoke(["execute", "--dry-run", "--config", str(config_path)])

    assert result.exit_code == 1  # overall run reports failure...
    assert good_table in result.output
    assert "Due rows" in result.output  # ...but the good policy still ran and reported


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_soft_delete_row_updates_due_rows_in_place(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    db.execute(
        f"CREATE TABLE {table} (id INTEGER, created_at TIMESTAMP, deleted_at TIMESTAMP NULL)"
    )
    for row_id, created_at in [(1, OLD), (2, OLD), (3, NEW)]:
        db.execute(
            f"INSERT INTO {table} (id, created_at, deleted_at) VALUES ({row_id}, '{created_at}', NULL)"
        )

    config_path = _write_config(
        tmp_path,
        db,
        table,
        extra_policy={
            "delete_row": False,
            "soft_delete_row": {"column": "deleted_at", "value": "2037-06-01 00:00:00"},
        },
    )

    result = invoke(["execute", "--config", str(config_path)])

    assert result.exit_code == 0
    assert db.count_rows(table) == 3  # rows stay in the table
    with db.engine.connect() as conn:
        deleted_at_values = [
            row[0] for row in conn.execute(sa.text(f"SELECT deleted_at FROM {table} ORDER BY id"))
        ]
    assert deleted_at_values[0] is not None  # row 1: due, tombstoned
    assert deleted_at_values[1] is not None  # row 2: due, tombstoned
    assert deleted_at_values[2] is None  # row 3: not due, untouched


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_soft_delete_row_dry_run_does_not_write(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    db.execute(
        f"CREATE TABLE {table} (id INTEGER, created_at TIMESTAMP, deleted_at TIMESTAMP NULL)"
    )
    db.execute(f"INSERT INTO {table} (id, created_at, deleted_at) VALUES (1, '{OLD}', NULL)")

    config_path = _write_config(
        tmp_path,
        db,
        table,
        extra_policy={
            "delete_row": False,
            "soft_delete_row": {"column": "deleted_at", "value": "2037-06-01 00:00:00"},
        },
    )

    result = invoke(["execute", "--dry-run", "--config", str(config_path)])

    assert result.exit_code == 0
    assert "Due rows" in result.output
    with db.engine.connect() as conn:
        deleted_at = conn.execute(
            sa.text(f"SELECT deleted_at FROM {table} WHERE id = 1")
        ).scalar_one()
    assert deleted_at is None


def test_rows_without_dry_run_is_rejected(tmp_path: Path) -> None:
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.safe_dump({"policies": []}))
    result = invoke(["execute", "--rows", "5", "--config", str(config_path)])
    assert result.exit_code != 0


def test_table_without_dry_run_is_rejected(tmp_path: Path) -> None:
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.safe_dump({"policies": []}))
    result = invoke(["execute", "--table", "whatever", "--config", str(config_path)])
    assert result.exit_code != 0
