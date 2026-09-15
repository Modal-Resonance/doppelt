from __future__ import annotations

import base64
import hashlib
import hmac
from pathlib import Path

import pytest
import sqlalchemy as sa
import yaml

from doppelt.models.key_source import compute_key_id
from tests.conftest import ALL_PROVIDERS, invoke
from tests.providers import DatabaseProvider

TEST_KEY = base64.b64encode(b"k" * 32).decode()
HASH_COLUMN = {"strategy": "hash", "hmac_key": f"literal:{TEST_KEY}"}
OLD = "2020-01-01 00:00:00"  # more than 90 days before "now" for the foreseeable future
NEW = "2037-01-01 00:00:00"  # MySQL's TIMESTAMP only supports values up to 2038-01-19


def _write_config(tmp_path: Path, provider: DatabaseProvider, table: str, columns: dict) -> Path:
    config = {
        "policies": [
            {
                "table": table,
                "connection": {"url": provider.connection_config().url},
                "retention": "90 days after updated_at",
                "timezone": "UTC",
                "primary_key": "id",
                "columns": columns,
            }
        ]
    }
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(config))
    return path


def _seed_table(provider: DatabaseProvider, table: str, rows: list[tuple]) -> None:
    provider.execute(
        f"CREATE TABLE {table} (id INTEGER, email TEXT, full_name TEXT, notes TEXT, "
        "status TEXT, age INTEGER, updated_at TIMESTAMP)"
    )
    for row_id, email, full_name, notes, status, age, updated_at in rows:
        provider.execute(
            f"INSERT INTO {table} (id, email, full_name, notes, status, age, updated_at) "
            f"VALUES ({row_id}, '{email}', '{full_name}', '{notes}', '{status}', {age}, "
            f"'{updated_at}')"
        )


def _select_one(db: DatabaseProvider, table: str, row_id: int) -> tuple:
    engine = sa.create_engine(db.connection_config().url)
    with engine.connect() as conn:
        return tuple(
            conn.execute(
                sa.text(
                    f"SELECT email, full_name, notes, status, age FROM {table} WHERE id = {row_id}"
                )
            ).one()
        )


def _expected_hash(value: str) -> str:
    """The value that `strategy: hash` writes for `value` under `TEST_KEY`."""
    digest = hmac.new(b"k" * 32, value.encode(), hashlib.sha256).hexdigest()
    return f"doppelt-hash:{compute_key_id(b'k' * 32)}:{digest}"


ALL_MASK_COLUMNS = {
    "email": HASH_COLUMN,
    "full_name": {"strategy": "mask", "mask": "partial:0:4:*"},
    "notes": {"strategy": "mask", "mask": None},
    "status": {"strategy": "mask", "mask": "literal:REMOVED"},
    "age": {"strategy": "mask", "mask": "empty"},
}


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_execute_masks_due_rows_with_all_strategies(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    _seed_table(
        db,
        table,
        [
            (1, "alice@example.com", "John Smith", "some notes", "active", 30, OLD),
            (2, "carol@example.com", "Jane Doe", "other notes", "active", 40, NEW),
        ],
    )
    config_path = _write_config(tmp_path, db, table, ALL_MASK_COLUMNS)

    result = invoke(["execute", "--config", str(config_path)])

    assert result.exit_code == 0, result.output
    assert "Masked rows" in result.output
    assert "Hashed rows" in result.output

    email, full_name, notes, status, age = _select_one(db, table, 1)
    assert email == _expected_hash("alice@example.com")
    assert full_name == "******mith"
    assert notes is None
    assert status == "REMOVED"
    assert age == 0

    email2, full_name2, notes2, status2, age2 = _select_one(db, table, 2)
    assert email2 == "carol@example.com"  # not due — untouched
    assert full_name2 == "Jane Doe"
    assert notes2 == "other notes"
    assert status2 == "active"
    assert age2 == 40


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_dry_run_does_not_mask(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    _seed_table(db, table, [(1, "alice@example.com", "John Smith", "notes", "active", 30, OLD)])
    config_path = _write_config(tmp_path, db, table, ALL_MASK_COLUMNS)

    result = invoke(["execute", "--dry-run", "--config", str(config_path)])

    assert result.exit_code == 0, result.output
    assert "Due rows" in result.output
    email, *_ = _select_one(db, table, 1)
    assert email == "alice@example.com"  # untouched


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_dry_run_rows_previews_computed_mask_values(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    _seed_table(db, table, [(1, "alice@example.com", "John Smith", "notes", "active", 30, OLD)])
    config_path = _write_config(tmp_path, db, table, ALL_MASK_COLUMNS)

    result = invoke(["execute", "--dry-run", "--rows", "5", "--config", str(config_path)])

    assert result.exit_code == 0, result.output
    output = _collapse_whitespace(result.output)
    # Rich truncates a cell this wide with an ellipsis, so only the start of the hashed value
    # survives. The other columns' values are short enough to check whole.
    assert "doppelt-hash:" in output
    assert "******mith" in output
    assert "REMOVED" in output
    email, *_ = _select_one(db, table, 1)
    assert email == "alice@example.com"  # preview only, nothing written


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_mixing_encrypt_and_mask_in_one_policy(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    _seed_table(db, table, [(1, "alice@example.com", "John Smith", "notes", "active", 30, OLD)])
    config_path = _write_config(
        tmp_path,
        db,
        table,
        {
            "email": {"strategy": "encrypt", "encryption_key": f"literal:{TEST_KEY}"},
            "notes": {"strategy": "mask", "mask": None},
        },
    )

    result = invoke(["execute", "--config", str(config_path)])

    assert result.exit_code == 0, result.output
    assert "Encrypted rows" in result.output
    assert "Masked rows" in result.output
    email, _full_name, notes, *_rest = _select_one(db, table, 1)
    assert email.startswith("doppelt-encrypted:")
    assert notes is None


# These validation-error tests don't exercise anything dialect-specific in a meaningful way (the
# type/constraint classification itself is covered per-provider by the round-trip tests above),
# so they run against SQLite only — mirrors test_encrypt_integration.py's approach.
@pytest.mark.parametrize("db", ["sqlite"], indirect=True)
def test_rejects_null_mask_on_not_null_column(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    db.execute(f"CREATE TABLE {table} (id INTEGER, status TEXT NOT NULL, updated_at TIMESTAMP)")
    db.execute(f"INSERT INTO {table} VALUES (1, 'active', '{OLD}')")
    config = {
        "policies": [
            {
                "table": table,
                "connection": {"url": db.connection_config().url},
                "retention": "90 days after updated_at",
                "timezone": "UTC",
                "primary_key": "id",
                "columns": {"status": {"strategy": "mask", "mask": None}},
            }
        ]
    }
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.safe_dump(config))

    result = invoke(["execute", "--config", str(config_path)])

    assert result.exit_code == 1
    assert "NOT NULL" in _collapse_whitespace(result.output)


@pytest.mark.parametrize("db", ["sqlite"], indirect=True)
def test_rejects_hash_on_non_text_column(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    db.execute(f"CREATE TABLE {table} (id INTEGER, age INTEGER, updated_at TIMESTAMP)")
    db.execute(f"INSERT INTO {table} VALUES (1, 30, '{OLD}')")
    config = {
        "policies": [
            {
                "table": table,
                "connection": {"url": db.connection_config().url},
                "retention": "90 days after updated_at",
                "timezone": "UTC",
                "primary_key": "id",
                "columns": {"age": HASH_COLUMN},
            }
        ]
    }
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.safe_dump(config))

    result = invoke(["execute", "--config", str(config_path)])

    assert result.exit_code == 1
    assert "only text columns" in _collapse_whitespace(result.output)


def _collapse_whitespace(text: str) -> str:
    """Undo Rich's line-wrapping so a multi-word phrase can be matched regardless of where the
    terminal-width-based renderer happened to break the line."""
    return " ".join(text.split())


# SQLite accepts a declared length but doesn't enforce it.
_LENGTH_ENFORCING_PROVIDERS = [provider for provider in ALL_PROVIDERS if provider.id != "sqlite"]


def _seed_short_text_table(db: DatabaseProvider, table: str, column_type: str) -> None:
    db.execute(
        f"CREATE TABLE {table} (id INTEGER, email {column_type}, status VARCHAR(30), "
        "updated_at TIMESTAMP)"
    )
    db.execute(f"INSERT INTO {table} VALUES (1, 'alice@example.com', 'active', '{OLD}')")


def _select_email_and_status(db: DatabaseProvider, table: str) -> tuple:
    engine = sa.create_engine(db.connection_config().url)
    with engine.connect() as conn:
        return tuple(conn.execute(sa.text(f"SELECT email, status FROM {table}")).one())


@pytest.mark.parametrize("db", _LENGTH_ENFORCING_PROVIDERS, indirect=True)
@pytest.mark.parametrize(
    "email_column",
    [
        # A hashed value is 86 characters long.
        pytest.param(HASH_COLUMN, id="hash"),
        pytest.param({"strategy": "mask", "mask": f"literal:{'x' * 31}"}, id="literal"),
    ],
)
def test_execute_fails_before_writing_when_a_new_value_does_not_fit_the_column(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str, email_column: dict
) -> None:
    table = unique_table_name
    _seed_short_text_table(db, table, "VARCHAR(30)")
    columns = {
        "email": email_column,
        "status": {"strategy": "mask", "mask": "literal:REMOVED"},
    }
    config_path = _write_config(tmp_path, db, table, columns)

    result = invoke(["execute", "--config", str(config_path)])

    assert result.exit_code != 0
    assert (
        "does not fit in column 'email', which is VARCHAR(30) and holds at most 30 characters"
        in _collapse_whitespace(result.output)
    )
    assert _select_email_and_status(db, table) == ("alice@example.com", "active")


@pytest.mark.mysql
@pytest.mark.parametrize("db", ["mysql"], indirect=True)
@pytest.mark.parametrize(
    "mask",
    [
        # 200 characters, but 400 bytes in UTF-8.
        pytest.param(f"literal:{'é' * 200}", id="literal"),
        # Replaces every one-byte character of the value with a two-byte one.
        pytest.param("partial:0:0:é", id="partial"),
    ],
)
def test_execute_fails_when_a_masked_value_does_not_fit_a_mysql_text_column_in_bytes(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str, mask: str
) -> None:
    # TINYTEXT holds at most 255 bytes, which can be fewer than 255 characters.
    table = unique_table_name
    db.execute(f"CREATE TABLE {table} (id INTEGER, email TINYTEXT, updated_at TIMESTAMP)")
    db.execute(f"INSERT INTO {table} VALUES (1, REPEAT('a', 200), '{OLD}')")
    columns = {"email": {"strategy": "mask", "mask": mask}}
    config_path = _write_config(tmp_path, db, table, columns)

    result = invoke(["execute", "--config", str(config_path)])

    assert result.exit_code != 0
    assert (
        "does not fit in column 'email', which is TINYTEXT and holds at most 255 bytes"
        in _collapse_whitespace(result.output)
    )


@pytest.mark.sqlite
@pytest.mark.parametrize("db", ["sqlite"], indirect=True)
def test_execute_warns_when_sqlite_does_not_enforce_the_length_a_hashed_value_exceeds(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    _seed_short_text_table(db, table, "VARCHAR(30)")
    columns = {"email": HASH_COLUMN}
    config_path = _write_config(tmp_path, db, table, columns)

    result = invoke(["execute", "--config", str(config_path)])

    assert result.exit_code == 0, result.output
    assert (
        "Warning: column 'email' is VARCHAR(30), but the database doesn't enforce its length of 30"
    ) in _collapse_whitespace(result.output)
    assert _select_email_and_status(db, table) == (_expected_hash("alice@example.com"), "active")


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_execute_twice_leaves_a_hashed_value_as_the_first_run_wrote_it(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    _seed_table(db, table, [(1, "alice@example.com", "John Smith", "notes", "active", 30, OLD)])
    config_path = _write_config(tmp_path, db, table, {"email": HASH_COLUMN})

    first_result = invoke(["execute", "--config", str(config_path)])
    assert first_result.exit_code == 0, first_result.output
    email_after_first_run, *_ = _select_one(db, table, 1)

    second_result = invoke(["execute", "--config", str(config_path)])
    assert second_result.exit_code == 0, second_result.output
    email_after_second_run, *_ = _select_one(db, table, 1)

    assert email_after_second_run == email_after_first_run


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_execute_warns_about_values_hashed_with_another_key_and_leaves_them(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    _seed_table(db, table, [(1, "alice@example.com", "John Smith", "notes", "active", 30, OLD)])
    first_result = invoke(
        ["execute", "--config", str(_write_config(tmp_path, db, table, {"email": HASH_COLUMN}))]
    )
    assert first_result.exit_code == 0, first_result.output
    email_after_first_run, *_ = _select_one(db, table, 1)

    other_key = base64.b64encode(b"o" * 32).decode()
    other_hash_column = {"strategy": "hash", "hmac_key": f"literal:{other_key}"}
    second_result = invoke(
        [
            "execute",
            "--config",
            str(_write_config(tmp_path, db, table, {"email": other_hash_column})),
        ]
    )

    assert second_result.exit_code == 0, second_result.output
    assert (
        f"Warning: column 'email' has 1 value hashed with another key ({compute_key_id(b'k' * 32)})"
    ) in _collapse_whitespace(second_result.output)
    email_after_second_run, *_ = _select_one(db, table, 1)
    assert email_after_second_run == email_after_first_run
