"""How MySQL runs the locking SELECT of a fetch-then-write update.

Before writing new values, `DueRows.write` locks the rows it is about to
update with `SELECT ... WHERE (key columns) IN (...) FOR UPDATE`. InnoDB locks every row the query *reads*,
not just the rows it returns. So the query plan decides how much of the table gets locked:

- Good: MySQL looks up each key in the primary key index (a "range" access on `PRIMARY`). Only
  the rows in the batch get locked.
- Bad: MySQL scans the whole table (access type "ALL"). Every row in the table gets locked until
  the transaction ends, and any other writer to the table has to wait.

When does the bad case happen? With the default settings of MySQL 8.0:

- When the key list doesn't fit in `range_optimizer_max_mem_size` (8 MiB by default). Each key
  takes about 300 bytes with a single-column key and about 700 bytes with a two-column key, so
  the limit is reached at roughly 30,000 keys and 13,000 keys respectively. Doppelt sends every
  due row in a single batch, so that means 30,000 (or 13,000) due rows.
- When the batch covers a large share of the table. Then a full scan is cheaper than looking up
  each key, and MySQL prefers it. This one isn't tested here.

PostgreSQL doesn't have this problem, because `FOR UPDATE` only locks the rows the query returns.
SQLite locks the whole database for every batch anyway.

These tests mimic that query on a real MySQL instead of calling Doppelt's code, so they can
change MySQL settings and inspect the plan without going through Doppelt. The queries have the
same shape Doppelt sends: `(id) IN ((0), (1), ...)` for a single-column key and
`(tenant_id, id) IN ((0, 0), ...)` for a composite one. They document MySQL's behavior
on the version pinned in `conftest.py`. If one of them starts failing after a MySQL upgrade, the
behavior described here has changed.
"""

from __future__ import annotations

import json
from collections.abc import Iterator

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.mysql

# Enough rows that scanning the whole table costs clearly more than looking up a batch of keys.
# On a small table, MySQL picks a full scan whatever the query looks like, and the tests would
# prove nothing.
TABLE_ROW_COUNT = 20_000
BATCH_SIZE = 1_000


@pytest.fixture(scope="module")
def engine(mysql_container) -> Iterator[sa.Engine]:
    """A MySQL engine with two seeded tables: `single_pk` keyed by `id`, and `composite_pk`
    keyed by `(tenant_id, id)`. Both hold `TABLE_ROW_COUNT` rows."""
    engine = sa.create_engine(mysql_container.get_connection_url())
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE IF EXISTS single_pk, composite_pk")
        conn.exec_driver_sql(
            "CREATE TABLE single_pk (id INT PRIMARY KEY, created_at DATETIME, secret TEXT)"
        )
        conn.exec_driver_sql(
            "CREATE TABLE composite_pk (tenant_id INT, id INT, created_at DATETIME, secret TEXT,"
            " PRIMARY KEY (tenant_id, id))"
        )
        conn.exec_driver_sql(
            "INSERT INTO single_pk VALUES (%s, '2020-01-01', 'x')",
            [(i,) for i in range(TABLE_ROW_COUNT)],
        )
        conn.exec_driver_sql(
            "INSERT INTO composite_pk VALUES (%s, %s, '2020-01-01', 'x')",
            [(i % 10, i) for i in range(TABLE_ROW_COUNT)],
        )
        # Refresh the statistics the optimizer uses to compare the cost of each plan.
        conn.exec_driver_sql("ANALYZE TABLE single_pk, composite_pk")
    yield engine
    engine.dispose()


def test_range_optimizer_memory_limit_is_the_default(engine: sa.Engine) -> None:
    # MySQL builds the "range" plan in memory, with roughly one entry per key in the IN list.
    # `range_optimizer_max_mem_size` caps that memory. Over the cap, MySQL drops the range plan
    # and scans the whole table (see the last test). The other tests rely on the default 8 MiB.
    with engine.connect() as conn:
        limit = conn.exec_driver_sql("SELECT @@range_optimizer_max_mem_size").scalar_one()
    assert limit == 8 * 1024 * 1024


def test_single_column_key_batch_locks_through_the_primary_key(engine: sa.Engine) -> None:
    keys = ", ".join(f"({i})" for i in range(BATCH_SIZE))
    plan = _explain(engine, f"SELECT id, secret FROM single_pk WHERE (id) IN ({keys}) FOR UPDATE")
    assert (plan["access_type"], plan["key"]) == ("range", "PRIMARY")


def test_composite_key_batch_locks_through_the_primary_key(engine: sa.Engine) -> None:
    # A composite key is matched with a row constructor: `(tenant_id, id) IN ((0, 0), ...)`.
    # MySQL turns it into a range plan just like a single-column IN list.
    keys = ", ".join(f"({i % 10}, {i})" for i in range(BATCH_SIZE))
    plan = _explain(
        engine,
        f"SELECT tenant_id, id, secret FROM composite_pk"
        f" WHERE (tenant_id, id) IN ({keys}) FOR UPDATE",
    )
    assert (plan["access_type"], plan["key"]) == ("range", "PRIMARY")


def test_batch_over_the_memory_limit_falls_back_to_a_full_scan(engine: sa.Engine) -> None:
    # Doppelt doesn't split the due rows into batches, so the IN list holds every due row. With
    # enough due rows, the range plan won't fit in `range_optimizer_max_mem_size`. Lowering the
    # limit reproduces that with a small list. MySQL then scans and locks the whole table, and
    # only says so with a warning, which Doppelt doesn't check.
    keys = ", ".join(f"({i})" for i in range(BATCH_SIZE))
    with engine.connect() as conn:
        # Session-only, so other tests keep the default. Note that 0 means "no limit".
        conn.exec_driver_sql("SET SESSION range_optimizer_max_mem_size = 1000")
        plan = _explain_with(
            conn, f"SELECT id, secret FROM single_pk WHERE (id) IN ({keys}) FOR UPDATE"
        )
        warning_codes = [row[1] for row in conn.exec_driver_sql("SHOW WARNINGS")]

    assert plan["access_type"] == "ALL"
    # ER_CAPACITY_EXCEEDED_IN_RANGE_OPTIMIZER: "Range optimization was not done for this query."
    assert 3170 in warning_codes


@pytest.mark.parametrize(
    ("table", "key_columns", "key_of", "too_little_per_key", "enough_per_key"),
    [
        pytest.param("single_pk", "(id)", lambda i: f"({i})", 200, 400, id="single"),
        pytest.param(
            "composite_pk",
            "(tenant_id, id)",
            lambda i: f"({i % 10}, {i})",
            500,
            900,
            id="composite",
        ),
    ],
)
def test_memory_needed_per_key(
    engine: sa.Engine,
    table: str,
    key_columns: str,
    key_of,
    too_little_per_key: int,
    enough_per_key: int,
) -> None:
    # How many due rows fit in the default 8 MiB before MySQL falls back to a full scan?
    # Measured on MySQL 8.0, each key takes about 260-310 bytes with a single-column key and
    # about 600-700 bytes with a two-column key. That's roughly 30,000 due rows for a
    # single-column key and 13,000 for a composite key. This test pins those ballpark figures.
    keys = ", ".join(key_of(i) for i in range(BATCH_SIZE))
    sql = f"SELECT * FROM {table} WHERE {key_columns} IN ({keys}) FOR UPDATE"
    with engine.connect() as conn:
        conn.exec_driver_sql(
            f"SET SESSION range_optimizer_max_mem_size = {too_little_per_key * BATCH_SIZE}"
        )
        assert _explain_with(conn, sql)["access_type"] == "ALL"
        conn.exec_driver_sql(
            f"SET SESSION range_optimizer_max_mem_size = {enough_per_key * BATCH_SIZE}"
        )
        assert _explain_with(conn, sql)["access_type"] == "range"


def _explain(engine: sa.Engine, sql: str) -> dict:
    """The plan MySQL picks for `sql`'s only table, as reported by `EXPLAIN FORMAT=JSON`."""
    with engine.connect() as conn:
        return _explain_with(conn, sql)


def _explain_with(conn: sa.Connection, sql: str) -> dict:
    explain_json = conn.exec_driver_sql(f"EXPLAIN FORMAT=JSON {sql}").scalar_one()
    return json.loads(explain_json)["query_block"]["table"]
