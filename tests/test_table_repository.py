from __future__ import annotations

from datetime import datetime

import pytest
import sqlalchemy as sa

from doppelt.infra.table_repository import DueRows, TableRepository
from doppelt.models.column_info import (
    EnforcedLengthLimit,
    LengthLimit,
    LengthUnit,
    NoLengthLimit,
    PaddedLengthLimit,
    UnenforcedLengthLimit,
)
from doppelt.models.row_for_update import BatchConflicted, BatchWritten, RowsForUpdate, RowUpdate
from tests.conftest import ALL_PROVIDERS
from tests.providers import EngineProvider


@pytest.mark.postgres
@pytest.mark.parametrize("db", ["postgres"], indirect=True)
def test_reflect_columns_detects_timezone_aware_timestamps(
    db: EngineProvider, unique_table_name: str
) -> None:
    with db.engine.begin() as conn:
        conn.exec_driver_sql(
            f"CREATE TABLE {unique_table_name} (id INTEGER, aware TIMESTAMPTZ, naive TIMESTAMP)"
        )

    column_infos = TableRepository(db.engine, unique_table_name).reflect_columns()

    is_timezone_aware_by_name = {info.name: info.is_timezone_aware for info in column_infos}
    assert is_timezone_aware_by_name == {"id": False, "aware": True, "naive": False}


@pytest.mark.parametrize(
    ("db", "columns", "expected_length_limits"),
    [
        pytest.param(
            "postgres",
            "short VARCHAR(30), fixed CHAR(10), body TEXT, raw BYTEA, amount INTEGER",
            [
                EnforcedLengthLimit(30, LengthUnit.CHARACTERS, "VARCHAR(30)"),
                PaddedLengthLimit(10, LengthUnit.CHARACTERS, "CHAR(10)"),
                NoLengthLimit(),
                NoLengthLimit(),
                NoLengthLimit(),
            ],
            marks=pytest.mark.postgres,
            id="postgres",
        ),
        pytest.param(
            "mysql",
            "short VARCHAR(30), fixed CHAR(10), tiny TINYTEXT, body TEXT, medium MEDIUMTEXT,"
            " huge LONGTEXT, raw VARBINARY(40), fixed_raw BINARY(16), blob_value BLOB,"
            " amount INTEGER",
            [
                EnforcedLengthLimit(30, LengthUnit.CHARACTERS, "VARCHAR(30)"),
                EnforcedLengthLimit(10, LengthUnit.CHARACTERS, "CHAR(10)"),
                EnforcedLengthLimit(255, LengthUnit.BYTES, "TINYTEXT"),
                EnforcedLengthLimit(65_535, LengthUnit.BYTES, "TEXT"),
                EnforcedLengthLimit(16_777_215, LengthUnit.BYTES, "MEDIUMTEXT"),
                NoLengthLimit(),
                EnforcedLengthLimit(40, LengthUnit.BYTES, "VARBINARY(40)"),
                PaddedLengthLimit(16, LengthUnit.BYTES, "BINARY(16)"),
                EnforcedLengthLimit(65_535, LengthUnit.BYTES, "BLOB"),
                NoLengthLimit(),
            ],
            marks=pytest.mark.mysql,
            id="mysql",
        ),
        pytest.param(
            "sqlite",
            "short VARCHAR(30), fixed CHAR(10), body TEXT, raw BLOB, amount INTEGER",
            [
                UnenforcedLengthLimit(30, "VARCHAR(30)"),
                UnenforcedLengthLimit(10, "CHAR(10)"),
                NoLengthLimit(),
                NoLengthLimit(),
                NoLengthLimit(),
            ],
            marks=pytest.mark.sqlite,
            id="sqlite",
        ),
    ],
    indirect=["db"],
)
def test_reflect_columns_finds_the_length_limit_of_each_column(
    db: EngineProvider,
    unique_table_name: str,
    columns: str,
    expected_length_limits: list[LengthLimit],
) -> None:
    db.execute(f"CREATE TABLE {unique_table_name} ({columns})")

    column_infos = TableRepository(db.engine, unique_table_name).reflect_columns()

    assert [info.length_limit for info in column_infos] == expected_length_limits


# Rows of a table keyed by `(tenant_id, id)`. `id` alone isn't unique, so a repository that only
# looked at one key column would update or check the wrong rows.
_COMPOSITE_KEY_ROWS = [(1, 1, "a@example.com"), (2, 1, "b@example.com"), (1, 2, "c@example.com")]
_CUTOFF = datetime(2030, 1, 1)  # noqa: DTZ001 - naive to match the naive TIMESTAMP column


def _seed_composite_key_table(db: EngineProvider, table: str) -> None:
    db.execute(
        f"CREATE TABLE {table} (tenant_id INTEGER, id INTEGER, email TEXT, updated_at TIMESTAMP,"
        " PRIMARY KEY (tenant_id, id))"
    )
    for tenant_id, row_id, email in _COMPOSITE_KEY_ROWS:
        db.execute(
            f"INSERT INTO {table} VALUES ({tenant_id}, {row_id}, '{email}', '2020-01-01 00:00:00')"
        )


def _composite_key_due_rows(repository: TableRepository) -> DueRows:
    return repository.due_rows("updated_at", _CUTOFF)


def _fetch_composite_key_rows(due_rows: DueRows) -> RowsForUpdate:
    return due_rows.fetch_for_update(("tenant_id", "id"), ["email"])


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_fetch_for_update_identifies_rows_by_every_key_column(
    db: EngineProvider, unique_table_name: str
) -> None:
    _seed_composite_key_table(db, unique_table_name)
    repository = TableRepository(db.engine, unique_table_name)

    rows = _fetch_composite_key_rows(_composite_key_due_rows(repository)).rows

    assert sorted((row.key_values, row.values["email"]) for row in rows) == sorted(
        ((tenant_id, row_id), email) for tenant_id, row_id, email in _COMPOSITE_KEY_ROWS
    )


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_write_writes_only_the_rows_matching_every_key_column(
    db: EngineProvider, unique_table_name: str
) -> None:
    _seed_composite_key_table(db, unique_table_name)
    repository = TableRepository(db.engine, unique_table_name)
    due_rows = _composite_key_due_rows(repository)
    rows_for_update = _fetch_composite_key_rows(due_rows)
    row = next(row for row in rows_for_update.rows if row.key_values == (2, 1))

    result = due_rows.write(
        rows_for_update, [RowUpdate(row.key_values, row.values, {"email": "masked"})]
    )

    assert result == BatchWritten(updated_count=1, not_found_keys=(), no_longer_due_keys=())
    assert _select_emails(db, unique_table_name) == [
        (1, 1, "a@example.com"),
        (1, 2, "c@example.com"),
        (2, 1, "masked"),
    ]


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_write_reports_a_concurrently_changed_row_by_its_key(
    db: EngineProvider, unique_table_name: str
) -> None:
    _seed_composite_key_table(db, unique_table_name)
    repository = TableRepository(db.engine, unique_table_name)
    due_rows = _composite_key_due_rows(repository)
    rows_for_update = _fetch_composite_key_rows(due_rows)
    db.execute(f"UPDATE {unique_table_name} SET email = 'changed' WHERE tenant_id = 2 AND id = 1")

    result = due_rows.write(
        rows_for_update,
        [
            RowUpdate(row.key_values, row.values, {"email": "masked"})
            for row in rows_for_update.rows
        ],
    )

    assert result == BatchConflicted(conflicted_key=(2, 1))
    assert "masked" not in [email for _, _, email in _select_emails(db, unique_table_name)]


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_write_reports_a_deleted_row_by_its_key(db: EngineProvider, unique_table_name: str) -> None:
    _seed_composite_key_table(db, unique_table_name)
    repository = TableRepository(db.engine, unique_table_name)
    due_rows = _composite_key_due_rows(repository)
    rows_for_update = _fetch_composite_key_rows(due_rows)
    db.execute(f"DELETE FROM {unique_table_name} WHERE tenant_id = 2 AND id = 1")

    result = due_rows.write(
        rows_for_update,
        [
            RowUpdate(row.key_values, row.values, {"email": "masked"})
            for row in rows_for_update.rows
        ],
    )

    assert result == BatchWritten(updated_count=2, not_found_keys=((2, 1),), no_longer_due_keys=())


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_write_leaves_alone_a_row_that_is_no_longer_due(
    db: EngineProvider, unique_table_name: str
) -> None:
    _seed_composite_key_table(db, unique_table_name)
    repository = TableRepository(db.engine, unique_table_name)
    due_rows = _composite_key_due_rows(repository)
    rows_for_update = _fetch_composite_key_rows(due_rows)
    # Another process moves the retention column past the cutoff after the rows were read, for
    # example because the user was active again. The row is no longer due.
    db.execute(
        f"UPDATE {unique_table_name} SET updated_at = '2031-01-01 00:00:00'"
        " WHERE tenant_id = 2 AND id = 1"
    )

    result = due_rows.write(
        rows_for_update,
        [
            RowUpdate(row.key_values, row.values, {"email": "masked"})
            for row in rows_for_update.rows
        ],
    )

    assert result == BatchWritten(updated_count=2, not_found_keys=(), no_longer_due_keys=((2, 1),))
    assert _select_emails(db, unique_table_name) == [
        (1, 1, "masked"),
        (1, 2, "masked"),
        (2, 1, "b@example.com"),
    ]


def _select_emails(db: EngineProvider, table: str) -> list[tuple]:
    with db.engine.connect() as conn:
        return [
            tuple(row)
            for row in conn.execute(
                sa.text(f"SELECT tenant_id, id, email FROM {table} ORDER BY tenant_id, id")
            )
        ]
