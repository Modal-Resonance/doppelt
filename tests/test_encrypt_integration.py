from __future__ import annotations

import base64
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest
import sqlalchemy as sa
import yaml

from tests.conftest import ALL_PROVIDERS, invoke
from tests.providers import DatabaseProvider, EngineProvider

TEST_KEY = base64.b64encode(b"k" * 32).decode()
OTHER_TEST_KEY = base64.b64encode(b"o" * 32).decode()
OLD = "2020-01-01 00:00:00"  # more than 90 days before "now" for the foreseeable future
NEW = "2037-01-01 00:00:00"  # MySQL's TIMESTAMP only supports values up to 2038-01-19


def _write_config(
    tmp_path: Path,
    provider: DatabaseProvider,
    table: str,
    column: str = "email",
    primary_key: str | list[str] = "id",
    key: str = TEST_KEY,
) -> Path:
    config = {
        "policies": [
            {
                "table": table,
                "connection": {"url": provider.connection_config().url},
                "retention": "90 days after updated_at",
                "timezone": "UTC",
                "primary_key": primary_key,
                "columns": {column: {"strategy": "encrypt", "encryption_key": f"literal:{key}"}},
            }
        ]
    }
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(config))
    return path


def _seed_table(
    provider: DatabaseProvider, table: str, rows: list[tuple[int, str | None, str]]
) -> None:
    provider.execute(f"CREATE TABLE {table} (id INTEGER, email TEXT, updated_at TIMESTAMP)")
    for row_id, email, updated_at in rows:
        email_sql = "NULL" if email is None else f"'{email}'"
        provider.execute(
            f"INSERT INTO {table} (id, email, updated_at) VALUES ({row_id}, {email_sql}, '{updated_at}')"
        )


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_execute_encrypts_due_rows_in_place(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    _seed_table(
        db, table, [(1, "alice@example.com", OLD), (2, None, OLD), (3, "carol@example.com", NEW)]
    )
    config_path = _write_config(tmp_path, db, table)

    result = invoke(["execute", "--config", str(config_path)])

    assert result.exit_code == 0, result.output
    assert "Encrypted rows" in result.output
    rows = {row[0]: row[1] for row in _select_all(db, table)}
    assert rows[1].startswith("doppelt-encrypted:")
    assert rows[2].startswith("doppelt-encrypted:")  # NULL is encrypted too
    assert rows[3] == "carol@example.com"  # not due yet — untouched


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_execute_encryption_is_idempotent(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    _seed_table(db, table, [(1, "alice@example.com", OLD)])
    config_path = _write_config(tmp_path, db, table)

    first = invoke(["execute", "--config", str(config_path)])
    assert first.exit_code == 0, first.output
    encrypted_value = _select_all(db, table)[0][1]

    second = invoke(["execute", "--config", str(config_path)])
    assert second.exit_code == 0, second.output
    assert _select_all(db, table)[0][1] == encrypted_value  # unchanged, not re-encrypted


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_execute_warns_about_values_encrypted_with_another_key_and_leaves_them(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    _seed_table(db, table, [(1, "alice@example.com", OLD), (2, "bob@example.com", OLD)])
    first = invoke(["execute", "--config", str(_write_config(tmp_path, db, table))])
    assert first.exit_code == 0, first.output
    encrypted_values = _select_all(db, table)
    old_key_id = encrypted_values[0][1].split(":")[1]

    second = invoke(
        ["execute", "--config", str(_write_config(tmp_path, db, table, key=OTHER_TEST_KEY))]
    )

    assert second.exit_code == 0, second.output
    assert (
        f"Warning: column 'email' has 2 values encrypted with another key ({old_key_id})"
    ) in _collapse_whitespace(second.output)
    assert _select_all(db, table) == encrypted_values


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_decrypt_fails_on_a_value_encrypted_with_another_key(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    _seed_table(db, table, [(1, "alice@example.com", OLD)])
    execute_result = invoke(["execute", "--config", str(_write_config(tmp_path, db, table))])
    assert execute_result.exit_code == 0, execute_result.output

    config_path = _write_config(tmp_path, db, table, key=OTHER_TEST_KEY)
    result = invoke(["decrypt", "--table", table, "--config", str(config_path)])

    assert result.exit_code != 0
    assert "column 'email': value was encrypted with key" in _collapse_whitespace(result.output)


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_dry_run_does_not_encrypt(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    _seed_table(db, table, [(1, "alice@example.com", OLD)])
    config_path = _write_config(tmp_path, db, table)

    result = invoke(["execute", "--dry-run", "--config", str(config_path)])

    assert result.exit_code == 0, result.output
    assert "Due rows" in result.output
    assert _select_all(db, table)[0][1] == "alice@example.com"  # untouched


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_decrypt_restores_original_values(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    _seed_table(
        db, table, [(1, "alice@example.com", OLD), (2, None, OLD), (3, "carol@example.com", NEW)]
    )
    config_path = _write_config(tmp_path, db, table)

    execute_result = invoke(["execute", "--config", str(config_path)])
    assert execute_result.exit_code == 0, execute_result.output

    result = invoke(["decrypt", "--table", table, "--config", str(config_path)])

    assert result.exit_code == 0, result.output
    lines = result.output.strip().splitlines()
    assert lines[0] == "id,email,updated_at"
    body = {line.split(",", 1)[0]: line for line in lines[1:]}
    assert body["1"] == f"1,alice@example.com,{OLD}"
    assert body["2"] == f"2,,{OLD}"
    assert "3" not in body  # row 3 was never encrypted (not due), so decrypt skips it


def _seed_binary_table(
    provider: DatabaseProvider, table: str, rows: list[tuple[int, bytes | None, str]]
) -> None:
    # Uses SQLAlchemy Core (not raw SQL text) so binary literals don't need dialect-specific
    # syntax (SQLite's X'...', Postgres's decode(...), MySQL's X'...' all differ).
    engine = sa.create_engine(provider.connection_config().url)
    metadata = sa.MetaData()
    sa_table = sa.Table(
        table,
        metadata,
        sa.Column("id", sa.Integer),
        sa.Column("payload", sa.LargeBinary),
        sa.Column("updated_at", sa.DateTime),
    )
    metadata.create_all(engine)
    with engine.begin() as conn:
        for row_id, payload, updated_at in rows:
            conn.execute(
                sa_table.insert().values(
                    id=row_id,
                    payload=payload,
                    # naive on purpose — this column is naive TIMESTAMP, matching _seed_table's
                    # raw-SQL-string inserts above and the policy's `timezone: UTC` interpretation.
                    updated_at=datetime.strptime(  # noqa: DTZ007
                        updated_at, "%Y-%m-%d %H:%M:%S"
                    ),
                )
            )


def _select_binary_payloads(provider: DatabaseProvider, table: str) -> dict[int, bytes | None]:
    engine = sa.create_engine(provider.connection_config().url)
    metadata = sa.MetaData()
    sa_table = sa.Table(table, metadata, autoload_with=engine)
    with engine.connect() as conn:
        result = conn.execute(sa.select(sa_table.c.id, sa_table.c.payload).order_by(sa_table.c.id))
        return {row.id: row.payload for row in result}


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_execute_encrypts_binary_column_in_place(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    original = bytes(range(256))  # every byte value, including ones that aren't valid UTF-8
    _seed_binary_table(db, table, [(1, original, OLD)])
    config_path = _write_config(tmp_path, db, table, column="payload")

    result = invoke(["execute", "--config", str(config_path)])

    assert result.exit_code == 0, result.output
    stored = _select_binary_payloads(db, table)[1]
    assert stored is not None
    assert stored != original
    assert stored.startswith(b"doppelt-encrypted:")


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_decrypt_restores_original_binary_value(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    original = bytes(range(256))
    _seed_binary_table(db, table, [(1, original, OLD)])
    config_path = _write_config(tmp_path, db, table, column="payload")

    execute_result = invoke(["execute", "--config", str(config_path)])
    assert execute_result.exit_code == 0, execute_result.output

    result = invoke(["decrypt", "--table", table, "--config", str(config_path)])

    assert result.exit_code == 0, result.output
    lines = result.output.strip().splitlines()
    assert lines[0] == "id,payload,updated_at"
    _, payload_hex, _ = lines[1].split(",")
    assert bytes.fromhex(payload_hex) == original  # exact byte-for-byte round trip, no "b64:" tag


@pytest.mark.parametrize("db", ["sqlite"], indirect=True)
def test_decrypt_ignores_mask_columns_in_a_mixed_policy(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    db.execute(f"CREATE TABLE {table} (id INTEGER, email TEXT, name TEXT, updated_at TIMESTAMP)")
    db.execute(f"INSERT INTO {table} VALUES (1, 'alice@example.com', 'Alice', '{OLD}')")
    config = {
        "policies": [
            {
                "table": table,
                "connection": {"url": db.connection_config().url},
                "retention": "90 days after updated_at",
                "timezone": "UTC",
                "primary_key": "id",
                "columns": {
                    "email": {"strategy": "encrypt", "encryption_key": f"literal:{TEST_KEY}"},
                    "name": {"strategy": "mask", "mask": None},
                },
            }
        ]
    }
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.safe_dump(config))

    execute_result = invoke(["execute", "--config", str(config_path)])
    assert execute_result.exit_code == 0, execute_result.output

    result = invoke(["decrypt", "--table", table, "--config", str(config_path)])

    assert result.exit_code == 0, result.output
    lines = result.output.strip().splitlines()
    assert lines[0] == "id,email,name,updated_at"
    assert lines[1] == f"1,alice@example.com,,{OLD}"


# These validation-error tests don't exercise anything dialect-specific in a meaningful way (the
# type/FK/CHECK classification itself is covered per-provider by the round-trip tests above), so
# they run against SQLite only, to avoid spinning up containers for cases that don't need them.
@pytest.mark.parametrize("db", ["sqlite"], indirect=True)
def test_rejects_unsupported_column_type(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    db.execute(f"CREATE TABLE {table} (id INTEGER, age INTEGER, updated_at TIMESTAMP)")
    db.execute(f"INSERT INTO {table} VALUES (1, 30, '{OLD}')")
    config_path = _write_config(tmp_path, db, table, column="age")

    result = invoke(["execute", "--config", str(config_path)])

    assert result.exit_code == 1
    assert "does not support in-place encryption" in _collapse_whitespace(result.output)


@pytest.mark.parametrize("db", ["sqlite"], indirect=True)
def test_rejects_primary_key_column(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    db.execute(f"CREATE TABLE {table} (id TEXT PRIMARY KEY, updated_at TIMESTAMP)")
    db.execute(f"INSERT INTO {table} VALUES ('a', '{OLD}')")
    config_path = _write_config(tmp_path, db, table, column="id")

    result = invoke(["execute", "--config", str(config_path)])

    assert result.exit_code == 1
    assert "PRIMARY KEY" in result.output


@pytest.mark.parametrize("db", ["sqlite"], indirect=True)
def test_rejects_check_constraint_column(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    db.execute(
        f"CREATE TABLE {table} (id INTEGER, email TEXT CHECK (length(email) > 0), updated_at TIMESTAMP)"
    )
    db.execute(f"INSERT INTO {table} VALUES (1, 'a@example.com', '{OLD}')")
    config_path = _write_config(tmp_path, db, table)

    result = invoke(["execute", "--config", str(config_path)])

    assert result.exit_code == 1
    assert "CHECK constraint" in result.output


def _collapse_whitespace(text: str) -> str:
    """Undo Rich's line-wrapping so a multi-word phrase can be matched regardless of where the
    terminal-width-based renderer happened to break the line."""
    return " ".join(text.split())


def _select_all(db: DatabaseProvider, table: str) -> list[tuple]:
    import sqlalchemy as sa

    engine = sa.create_engine(db.connection_config().url)
    with engine.connect() as conn:
        return [
            tuple(row)
            for row in conn.execute(sa.text(f"SELECT id, email FROM {table} ORDER BY id"))
        ]


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_execute_encrypts_due_rows_with_composite_primary_key(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    # `id` alone isn't unique, so every key column must be used to tell rows apart.
    table = unique_table_name
    db.execute(
        f"CREATE TABLE {table} (tenant_id INTEGER, id INTEGER, email TEXT, updated_at TIMESTAMP,"
        " PRIMARY KEY (tenant_id, id))"
    )
    for tenant_id, row_id, email, updated_at in [
        (1, 1, "alice@example.com", OLD),
        (2, 1, "bob@example.com", OLD),
        (2, 2, "carol@example.com", NEW),
    ]:
        db.execute(f"INSERT INTO {table} VALUES ({tenant_id}, {row_id}, '{email}', '{updated_at}')")
    config_path = _write_config(tmp_path, db, table, primary_key=["tenant_id", "id"])

    result = invoke(["execute", "--config", str(config_path)])

    assert result.exit_code == 0, result.output
    engine = sa.create_engine(db.connection_config().url)
    with engine.connect() as conn:
        emails = {
            (tenant_id, row_id): email
            for tenant_id, row_id, email in conn.execute(
                sa.text(f"SELECT tenant_id, id, email FROM {table}")
            )
        }
    assert emails[(1, 1)].startswith("doppelt-encrypted:")
    assert emails[(2, 1)].startswith("doppelt-encrypted:")
    assert emails[(2, 2)] == "carol@example.com"  # not due yet


# "alice@example.com" fits in 30 characters, but its encrypted value is about 80 characters long.
_SHORT_EMAIL_COLUMN = "email VARCHAR(30)"
# SQLite accepts a declared length but doesn't enforce it.
_LENGTH_ENFORCING_PROVIDERS = [provider for provider in ALL_PROVIDERS if provider.id != "sqlite"]


@pytest.mark.parametrize("db", _LENGTH_ENFORCING_PROVIDERS, indirect=True)
def test_execute_fails_when_an_encrypted_value_does_not_fit_the_column(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    db.execute(f"CREATE TABLE {table} (id INTEGER, {_SHORT_EMAIL_COLUMN}, updated_at TIMESTAMP)")
    db.execute(f"INSERT INTO {table} VALUES (1, 'alice@example.com', '{OLD}')")
    config_path = _write_config(tmp_path, db, table)

    result = invoke(["execute", "--config", str(config_path)])

    assert result.exit_code != 0
    assert (
        "does not fit in column 'email', which is VARCHAR(30) and holds at most 30 characters"
        in _collapse_whitespace(result.output)
    )
    assert _select_all(db, table)[0][1] == "alice@example.com"


@pytest.mark.mysql
@pytest.mark.parametrize("db", ["mysql"], indirect=True)
def test_execute_fails_instead_of_truncating_an_encrypted_value_in_non_strict_mysql(
    tmp_path: Path, db: EngineProvider, unique_table_name: str
) -> None:
    # Without strict mode, MySQL cuts a value that is too long down to the column's length and
    # only warns, which would store an encrypted value that can never be decrypted.
    non_strict_db = replace(db, url=f"{db.url}?init_command=SET%20SESSION%20sql_mode%3D%27%27")
    table = unique_table_name
    db.execute(f"CREATE TABLE {table} (id INTEGER, {_SHORT_EMAIL_COLUMN}, updated_at TIMESTAMP)")
    db.execute(f"INSERT INTO {table} VALUES (1, 'alice@example.com', '{OLD}')")
    config_path = _write_config(tmp_path, non_strict_db, table)

    result = invoke(["execute", "--config", str(config_path)])

    assert result.exit_code != 0
    assert (
        "does not fit in column 'email', which is VARCHAR(30) and holds at most 30 characters"
        in _collapse_whitespace(result.output)
    )
    assert _select_all(db, table)[0][1] == "alice@example.com"


@pytest.mark.mysql
@pytest.mark.parametrize("db", ["mysql"], indirect=True)
def test_execute_fails_when_an_encrypted_value_does_not_fit_a_mysql_text_column(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    # A MySQL TEXT column holds at most 65,535 bytes without declaring it. A 50,000-character
    # value fits, but its encrypted value is about 66,700 characters long.
    table = unique_table_name
    db.execute(f"CREATE TABLE {table} (id INTEGER, email TEXT, updated_at TIMESTAMP)")
    db.execute(f"INSERT INTO {table} VALUES (1, REPEAT('a', 50000), '{OLD}')")
    config_path = _write_config(tmp_path, db, table)

    result = invoke(["execute", "--config", str(config_path)])

    assert result.exit_code != 0
    assert (
        "does not fit in column 'email', which is TEXT and holds at most 65535 bytes"
        in _collapse_whitespace(result.output)
    )
    assert _select_all(db, table)[0][1] == "a" * 50_000


@pytest.mark.sqlite
@pytest.mark.parametrize("db", ["sqlite"], indirect=True)
def test_execute_warns_when_sqlite_does_not_enforce_the_column_length(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    db.execute(f"CREATE TABLE {table} (id INTEGER, {_SHORT_EMAIL_COLUMN}, updated_at TIMESTAMP)")
    db.execute(f"INSERT INTO {table} VALUES (1, 'alice@example.com', '{OLD}')")
    config_path = _write_config(tmp_path, db, table)

    result = invoke(["execute", "--config", str(config_path)])

    assert result.exit_code == 0, result.output
    assert (
        "Warning: column 'email' is VARCHAR(30), but the database doesn't enforce its length of 30"
    ) in _collapse_whitespace(result.output)
    encrypted_value = _select_all(db, table)[0][1]
    assert encrypted_value.startswith("doppelt-encrypted:")
    assert len(encrypted_value) > 30


# MySQL strips the spaces that pad a CHAR(n) value when it is read, and SQLite doesn't pad it.
@pytest.mark.parametrize(
    "db", [provider for provider in ALL_PROVIDERS if provider.id != "postgres"], indirect=True
)
def test_decrypt_restores_a_value_encrypted_in_a_fixed_length_text_column(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    db.execute(f"CREATE TABLE {table} (id INTEGER, email CHAR(200), updated_at TIMESTAMP)")
    db.execute(f"INSERT INTO {table} VALUES (1, 'alice@example.com', '{OLD}')")
    config_path = _write_config(tmp_path, db, table)

    execute_result = invoke(["execute", "--config", str(config_path)])
    assert execute_result.exit_code == 0, execute_result.output

    result = invoke(["decrypt", "--table", table, "--config", str(config_path)])

    assert result.exit_code == 0, result.output
    _, email, _ = result.output.strip().splitlines()[1].split(",")
    assert email == "alice@example.com"


@pytest.mark.postgres
@pytest.mark.parametrize("db", ["postgres"], indirect=True)
def test_execute_rejects_a_fixed_length_text_column_in_postgres(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    # PostgreSQL pads a CHAR(n) value with spaces and returns them on read. The encrypted value
    # of a padded value never fits in the column.
    table = unique_table_name
    db.execute(f"CREATE TABLE {table} (id INTEGER, email CHAR(200), updated_at TIMESTAMP)")
    db.execute(f"INSERT INTO {table} VALUES (1, 'alice@example.com', '{OLD}')")
    config_path = _write_config(tmp_path, db, table)

    result = invoke(["execute", "--config", str(config_path)])

    assert result.exit_code != 0
    assert (
        "cannot encrypt column 'email': CHAR(200) pads every value to its full length, so an "
        "encrypted value never fits. Use VARCHAR instead."
    ) in _collapse_whitespace(result.output)
    assert _select_all(db, table)[0][1].rstrip() == "alice@example.com"


@pytest.mark.mysql
@pytest.mark.parametrize("db", ["mysql"], indirect=True)
def test_execute_rejects_a_fixed_length_binary_column(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    # MySQL pads a shorter value in a BINARY(n) column with zero bytes and returns them on read.
    # They would become part of the encrypted value, which could then never be decrypted.
    table = unique_table_name
    db.execute(f"CREATE TABLE {table} (id INTEGER, payload BINARY(200), updated_at TIMESTAMP)")
    db.execute(f"INSERT INTO {table} VALUES (1, 'secret', '{OLD}')")
    config_path = _write_config(tmp_path, db, table, column="payload")

    result = invoke(["execute", "--config", str(config_path)])

    assert result.exit_code != 0
    assert (
        "cannot encrypt column 'payload': BINARY(200) pads every value to its full length, so an "
        "encrypted value never fits. Use VARBINARY instead."
    ) in _collapse_whitespace(result.output)
    stored = _select_binary_payloads(db, table)[1]
    assert stored is not None
    assert stored.rstrip(b"\x00") == b"secret"


@pytest.mark.sqlite
@pytest.mark.parametrize("db", ["sqlite"], indirect=True)
def test_decrypt_reports_an_encrypted_column_missing_from_the_table(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    _seed_table(db, table, [(1, "alice@example.com", OLD)])
    config_path = _write_config(tmp_path, db, table, column="mail")

    result = invoke(["decrypt", "--table", table, "--config", str(config_path)])

    assert result.exit_code == 1
    assert f"column 'mail' does not exist on table {table!r}" in _collapse_whitespace(result.output)


@pytest.mark.sqlite
@pytest.mark.parametrize("db", ["sqlite"], indirect=True)
@pytest.mark.parametrize(
    ("dry_run_options", "updated_at"),
    [
        pytest.param([], OLD, id="without-rows"),
        pytest.param(["--rows", "5"], NEW, id="no-due-rows"),
    ],
)
def test_dry_run_rejects_a_column_that_cannot_be_encrypted_without_previewing_rows(
    tmp_path: Path,
    db: DatabaseProvider,
    unique_table_name: str,
    dry_run_options: list[str],
    updated_at: str,
) -> None:
    table = unique_table_name
    db.execute(f"CREATE TABLE {table} (id INTEGER, age INTEGER, updated_at TIMESTAMP)")
    db.execute(f"INSERT INTO {table} VALUES (1, 30, '{updated_at}')")
    config_path = _write_config(tmp_path, db, table, column="age")

    result = invoke(["execute", "--dry-run", *dry_run_options, "--config", str(config_path)])

    assert result.exit_code == 1
    assert "cannot encrypt column 'age'" in _collapse_whitespace(result.output)


def _encrypt_policy(table: str, connection: object, column: str) -> dict[str, object]:
    return {
        "table": table,
        "connection": connection,
        "retention": "90 days after updated_at",
        "timezone": "UTC",
        "primary_key": "id",
        "columns": {column: {"strategy": "encrypt", "encryption_key": f"literal:{TEST_KEY}"}},
    }


@pytest.mark.sqlite
@pytest.mark.parametrize("db", ["sqlite"], indirect=True)
def test_decrypt_decrypts_the_columns_of_every_policy_on_the_table(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    db.execute(f"CREATE TABLE {table} (id INTEGER, email TEXT, name TEXT, updated_at TIMESTAMP)")
    db.execute(f"INSERT INTO {table} VALUES (1, 'alice@example.com', 'Alice', '{OLD}')")
    connection = {"url": db.connection_config().url}
    config = {
        "policies": [
            _encrypt_policy(table, connection, "email"),
            _encrypt_policy(table, connection, "name"),
        ]
    }
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.safe_dump(config))
    execute_result = invoke(["execute", "--config", str(config_path)])
    assert execute_result.exit_code == 0, execute_result.output

    result = invoke(["decrypt", "--table", table, "--config", str(config_path)])

    assert result.exit_code == 0, result.output
    assert result.output.strip().splitlines() == [
        "id,email,name,updated_at",
        f"1,alice@example.com,Alice,{OLD}",
    ]


def _write_config_with_two_databases(tmp_path: Path, db: DatabaseProvider, table: str) -> Path:
    """Seed `table` in `db` and in a second SQLite database, and write a config that encrypts
    its `email` column in both, through the connections `primary` and `archive`."""
    _seed_table(db, table, [(1, "alice@example.com", OLD)])
    archive_url = f"sqlite:///{tmp_path / 'archive.db'}"
    with sa.create_engine(archive_url).begin() as archive_connection:
        archive_connection.execute(
            sa.text(f"CREATE TABLE {table} (id INTEGER, email TEXT, updated_at TIMESTAMP)")
        )
        archive_connection.execute(
            sa.text(f"INSERT INTO {table} VALUES (2, 'bob@example.com', '{OLD}')")
        )
    config = {
        "connections": [
            {"id": "primary", "url": db.connection_config().url},
            {"id": "archive", "url": archive_url},
        ],
        "policies": [
            _encrypt_policy(table, "primary", "email"),
            _encrypt_policy(table, "archive", "email"),
        ],
    }
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.safe_dump(config))
    execute_result = invoke(["execute", "--config", str(config_path)])
    assert execute_result.exit_code == 0, execute_result.output
    return config_path


@pytest.mark.sqlite
@pytest.mark.parametrize("db", ["sqlite"], indirect=True)
def test_decrypt_asks_for_a_connection_when_the_table_is_in_several_databases(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    config_path = _write_config_with_two_databases(tmp_path, db, table)

    result = invoke(["decrypt", "--table", table, "--config", str(config_path)])

    assert result.exit_code == 1
    assert (
        f"table {table!r} is in more than one database. Choose one with --connection: "
        "'primary', 'archive'"
    ) in _collapse_whitespace(result.output)


@pytest.mark.sqlite
@pytest.mark.parametrize("db", ["sqlite"], indirect=True)
def test_decrypt_decrypts_the_table_in_the_chosen_connection(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    config_path = _write_config_with_two_databases(tmp_path, db, table)

    result = invoke(
        ["decrypt", "--table", table, "--connection", "archive", "--config", str(config_path)]
    )

    assert result.exit_code == 0, result.output
    assert result.output.strip().splitlines() == ["id,email,updated_at", f"2,bob@example.com,{OLD}"]


@pytest.mark.sqlite
@pytest.mark.parametrize("db", ["sqlite"], indirect=True)
def test_decrypt_reports_a_connection_without_a_policy_for_the_table(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    table = unique_table_name
    _seed_table(db, table, [(1, "alice@example.com", OLD)])
    config_path = _write_config(tmp_path, db, table)

    result = invoke(
        ["decrypt", "--table", table, "--connection", "archive", "--config", str(config_path)]
    )

    assert result.exit_code == 1
    assert f"no policy for table {table!r} uses the connection 'archive'" in (
        _collapse_whitespace(result.output)
    )
