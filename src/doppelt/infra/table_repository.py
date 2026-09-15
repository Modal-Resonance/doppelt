from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from datetime import datetime
from types import MappingProxyType
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import mysql, postgresql
from sqlalchemy.engine import RowMapping

from doppelt.models.column_info import (
    ColumnCategory,
    ColumnInfo,
    EnforcedLengthLimit,
    LengthLimit,
    LengthUnit,
    NoLengthLimit,
    PaddedLengthLimit,
    UnenforcedLengthLimit,
)
from doppelt.models.config import ConnectionConfig
from doppelt.models.row_for_update import (
    BatchConflicted,
    BatchWriteResult,
    BatchWritten,
    RowForUpdate,
    RowsForUpdate,
    RowUpdate,
)

# MySQL and MariaDB types whose maximum length is fixed by the type, in bytes. LONGTEXT and
# LONGBLOB hold up to 4 GiB, more than Doppelt would ever write, so they are left out.
_MYSQL_TYPE_MAX_LENGTHS: Mapping[type[sa.types.TypeEngine], int] = MappingProxyType(
    {
        mysql.TINYTEXT: 255,
        mysql.TEXT: 65_535,
        mysql.MEDIUMTEXT: 16_777_215,
        sa.BLOB: 65_535,
    }
)


def make_engine(connection: ConnectionConfig) -> sa.Engine:
    return sa.create_engine(connection.url)


class TableRepository:
    """Reads and writes the rows of one table. Services access the database only through this
    class and the `DueRows` it returns.

    Args:
        engine: Database engine to read from and write to.
        table_name: The table this repository operates on.
    """

    def __init__(self, engine: sa.Engine, table_name: str) -> None:
        self._engine = engine
        self._table_name = table_name

    def due_rows(self, retention_column: str, cutoff: datetime) -> DueRows:
        """The rows of this table whose `retention_column` is older than `cutoff`.

        Args:
            retention_column: The column the retention rule is measured from.
            cutoff: Rows whose `retention_column` is older than this are due.
        """
        return DueRows(self._engine, self._table_name, retention_column, cutoff)

    def fetch_all_rows(self, column_names: list[str]) -> Iterator[RowMapping]:
        """Yield every row of this table, unfiltered.

        Only a batch of rows is held in memory at a time, so a table of any size can be read.
        The connection stays open until the iteration ends.

        Args:
            column_names: The columns to read.

        Returns:
            Each row's value of every column in `column_names`, by column name.
        """
        query = sa.select(*(sa.column(name) for name in column_names)).select_from(
            sa.table(self._table_name)
        )
        with self._engine.connect() as connection:
            # `stream_results` asks the driver for a server-side cursor, which Postgres and MySQL
            # support and SQLite ignores. Without it, the driver reads the whole result into
            # memory before returning the first row. `yield_per` sets the size of each batch.
            result = connection.execution_options(stream_results=True, yield_per=1000).execute(
                query
            )
            yield from result.mappings()

    def reflect_columns(self) -> list[ColumnInfo]:
        """This table's columns, in the order the database reports them.

        Raises:
            ValueError: If the table doesn't exist.
        """
        inspector = sa.inspect(self._engine)
        if not inspector.has_table(self._table_name):
            raise ValueError(f"table {self._table_name!r} does not exist")

        columns = inspector.get_columns(self._table_name)
        fk_columns = {
            name
            for fk in inspector.get_foreign_keys(self._table_name)
            for name in fk["constrained_columns"]
        }
        column_names = {column["name"] for column in columns}
        check_columns = _get_columns_referenced_by_check_constraints(
            inspector, self._table_name, column_names
        )
        unique_columns = _get_single_column_unique_columns(inspector, self._table_name)

        return [
            ColumnInfo(
                name=column["name"],
                category=(category := _classify_column_type(column["type"])),
                # SQLAlchemy's DateTime, and the dialect timestamp types built on it, expose
                # `timezone`. A column without that attribute is treated as naive.
                is_timezone_aware=bool(getattr(column["type"], "timezone", False)),
                is_generated=column.get("computed") is not None,
                has_foreign_key=column["name"] in fk_columns,
                has_check=column["name"] in check_columns,
                is_primary_key=bool(column.get("primary_key")),
                nullable=bool(column.get("nullable", True)),
                is_unique=column["name"] in unique_columns,
                enum_members=(
                    tuple(column["type"].enums) if isinstance(column["type"], sa.Enum) else None
                ),
                length_limit=_reflect_length_limit(column["type"], category, self._engine.dialect),
            )
            for column in columns
        ]


class DueRows:
    """The rows of one table that are due: those whose retention column is older than a cutoff.

    Nothing is read when a `DueRows` is created. Each method runs its own statement, so two calls
    can see different rows if another process changes the table in between.

    Args:
        engine: Database engine to read from and write to.
        table_name: The table the rows belong to.
        retention_column: The column the retention rule is measured from.
        cutoff: Rows whose `retention_column` is older than this are due.
    """

    def __init__(
        self, engine: sa.Engine, table_name: str, retention_column: str, cutoff: datetime
    ) -> None:
        self._engine = engine
        self._table_name = table_name
        self._retention_column = retention_column
        self._cutoff = cutoff

    def count(self) -> int:
        """How many rows are due."""
        with self._engine.connect() as conn:
            return conn.execute(
                _build_select_count(self._table_name, self._retention_column),
                {"cutoff": self._cutoff},
            ).scalar_one()

    def fetch_page(self, limit: int, offset: int) -> list[dict[str, Any]]:
        """A page of due rows, ordered by the retention column, for dry-run sampling. The rows are
        plain dicts because they're never written back."""
        statement = _build_select_rows(
            self._table_name, self._retention_column, self._engine, limit, offset
        )
        with self._engine.connect() as conn:
            result = conn.execute(statement, {"cutoff": self._cutoff})
            return [dict(row._mapping) for row in result]

    def delete(self) -> int:
        """Delete every due row. Returns the number deleted."""
        with self._engine.begin() as conn:
            result = conn.execute(
                _build_delete(self._table_name, self._retention_column), {"cutoff": self._cutoff}
            )
            return result.rowcount

    def update(self, sets: list[tuple[str, Any]]) -> int:
        """Write the same values to every due row, in one transaction.

        Args:
            sets: `(set_column, new_value)` pairs to write.

        Returns:
            The number of rows updated.
        """
        rowcount = 0
        with self._engine.begin() as conn:
            # Every statement targets the same due rows, so the last rowcount stands for all.
            for set_column, new_value in sets:
                statement = _build_update_column(
                    self._table_name, self._retention_column, set_column
                )
                result = conn.execute(statement, {"cutoff": self._cutoff, "new_value": new_value})
                rowcount = result.rowcount
        return rowcount

    def fetch_for_update(self, primary_key: tuple[str, ...], columns: list[str]) -> RowsForUpdate:
        """Fetch every due row, so that new values can be computed from the current ones and
        written back with `write`.

        Despite its name, this isn't a SQL `SELECT ... FOR UPDATE`, and the rows aren't locked.
        Locking them here would keep every due row locked while all the new values are computed
        and written, which can take a long time and, on MySQL, can lock the whole table.
        `write` locks each batch of rows only while it writes them, after checking
        that they still hold the values read here.

        Args:
            primary_key: The columns that together identify each row.
            columns: The columns (besides `primary_key`) to fetch, in the order to read them back.

        Returns:
            The rows, one per due row, which can be written back with `write`.
        """
        metadata = sa.MetaData()
        table = sa.Table(self._table_name, metadata, autoload_with=self._engine)
        key_size = len(primary_key)
        select_columns = [table.columns[c] for c in (*primary_key, *columns)]
        # A plain SELECT with no lock. `write` locks the rows later.
        statement = sa.select(*select_columns).where(
            table.columns[self._retention_column] < self._cutoff
        )
        with self._engine.connect() as conn:
            result = conn.execute(statement)
            rows = tuple(
                RowForUpdate(tuple(row[:key_size]), dict(zip(columns, row[key_size:], strict=True)))
                for row in result
            )
        return RowsForUpdate(primary_key, rows)

    def write(
        self, rows_for_update: RowsForUpdate, row_updates: list[RowUpdate]
    ) -> BatchWriteResult:
        """Locks all rows in `row_updates`, verifies their current values still match each
        `RowUpdate.old_values`, and writes their `new_values`, in one transaction. Aborts (no
        writes) if any row's live value has changed since it was fetched, so a concurrent writer's
        change is never silently overwritten.

        A row that is no longer due, because another process changed its retention column since
        it was read, is left as it is and reported in `no_longer_due_keys`. It doesn't abort the
        batch, since nothing is written to it.

        This is where the rows get locked. `fetch_for_update` reads them without a lock, so that
        each lock lasts only as long as one call to `write`.

        Args:
            rows_for_update: The rows, as returned by `fetch_for_update`, that `row_updates` were
                computed from. They tell which key column each of a row's key values belongs to.
            row_updates: The rows to write, all changing the same columns.
        """
        if not row_updates:
            return BatchWritten(0, (), ())

        metadata = sa.MetaData()
        table = sa.Table(self._table_name, metadata, autoload_with=self._engine)
        expected_columns = list(row_updates[0].old_values.keys())
        update_columns = list(row_updates[0].new_values.keys())
        primary_key = rows_for_update.primary_key
        key_columns = [table.columns[c] for c in primary_key]
        key_values = [ru.key_values for ru in row_updates]

        is_sqlite = self._engine.dialect.name == "sqlite"

        with self._engine.connect() as conn:
            if is_sqlite:
                # SQLite has no row-level locking; BEGIN IMMEDIATE acquires a write lock for the
                # whole database for the duration of this transaction.
                conn.exec_driver_sql("BEGIN IMMEDIATE")
            try:
                # `(a, b) IN ((1, 2), ...)`. A single-column key renders as `(a) IN ((1), ...)`,
                # which every supported database treats as a plain `a IN (1, ...)`.
                select_statement = sa.select(
                    *key_columns,
                    # Checked again under the lock, because the row may have stopped being due
                    # since it was read. NULL compares as not due, like in `fetch_for_update`.
                    (table.columns[self._retention_column] < self._cutoff).label("is_due"),
                    *(table.columns[c] for c in expected_columns),
                ).where(sa.tuple_(*key_columns).in_(key_values))
                if not is_sqlite:
                    # The actual `SELECT ... FOR UPDATE` of the fetch-then-write. The rows stay
                    # locked until this transaction ends.
                    select_statement = select_statement.with_for_update()

                key_size = len(primary_key)
                locked_rows = [
                    (
                        tuple(row[:key_size]),
                        # MySQL and SQLite return the comparison as 0 or 1.
                        bool(row[key_size]),
                        dict(zip(expected_columns, row[key_size + 1 :], strict=True)),
                    )
                    for row in conn.execute(select_statement)
                ]
                locked_keys = frozenset(key for key, _, _ in locked_rows)
                # The rows that are still due, by key. Only these are checked and written.
                current_rows: dict[tuple[Any, ...], dict[str, Any]] = {
                    key: values for key, is_due, values in locked_rows if is_due
                }

                not_found_keys = tuple(key for key in key_values if key not in locked_keys)
                no_longer_due_keys = tuple(
                    key for key in key_values if key in locked_keys and key not in current_rows
                )

                conflicted = next(
                    (
                        ru
                        for ru in row_updates
                        if ru.key_values in current_rows
                        and current_rows[ru.key_values] != ru.old_values
                    ),
                    None,
                )
                if conflicted is not None:
                    conn.rollback()
                    return BatchConflicted(conflicted.key_values)

                matched = [ru for ru in row_updates if ru.key_values in current_rows]
                if matched:
                    # The key's bind parameters get a `_key_` prefix and a position so they can't
                    # clash with the updated columns' bind parameters, which use the column names.
                    key_parameter_names = [f"_key_{i}" for i in range(key_size)]
                    update_statement = (
                        sa.update(table)
                        .where(
                            *(
                                column == sa.bindparam(name)
                                for column, name in zip(
                                    key_columns, key_parameter_names, strict=True
                                )
                            )
                        )
                        .values({c: sa.bindparam(c) for c in update_columns})
                    )
                    conn.execute(
                        update_statement,
                        [
                            {
                                **dict(zip(key_parameter_names, ru.key_values, strict=True)),
                                **ru.new_values,
                            }
                            for ru in matched
                        ],
                    )

                conn.commit()
                return BatchWritten(len(matched), not_found_keys, no_longer_due_keys)
            except Exception:
                conn.rollback()
                raise


def _cutoff_bindparam() -> sa.BindParameter:
    # The explicit type makes SQLAlchemy's dialect-aware bind processor format the datetime.
    # Without it, the raw datetime goes to the driver's implicit adapter, which some drivers
    # deprecate (e.g. the stdlib sqlite3 since Python 3.12).
    return sa.bindparam("cutoff", type_=sa.DateTime())


def _build_select_count(table_name: str, column_name: str) -> sa.Select:
    table = sa.table(table_name, sa.column(column_name))
    return (
        sa.select(sa.func.count())
        .select_from(table)
        .where(sa.column(column_name) < _cutoff_bindparam())
    )


def _build_select_rows(
    table_name: str, column_name: str, engine: sa.Engine, limit: int, offset: int
) -> sa.Select:
    """Build a paged `SELECT` of due rows, ordered by the retention column.

    Args:
        table_name: Table to read.
        column_name: Retention column to filter and order by.
        engine: Database engine, needed to reflect `table_name`'s columns.
        limit: Maximum number of rows to return.
        offset: Number of matching rows to skip before `limit` takes effect.

    Returns:
        `SELECT * FROM table_name WHERE column_name < :cutoff ORDER BY column_name ASC LIMIT
        limit OFFSET offset`, with `:cutoff` an unbound parameter (see `_cutoff_bindparam`).
    """
    metadata = sa.MetaData()
    table = sa.Table(table_name, metadata, autoload_with=engine)
    return (
        sa.select(table)
        .where(table.columns[column_name] < _cutoff_bindparam())
        .order_by(table.columns[column_name].asc())
        .limit(limit)
        .offset(offset)
    )


def _build_delete(table_name: str, column_name: str) -> sa.Delete:
    table = sa.table(table_name, sa.column(column_name))
    return sa.delete(table).where(sa.column(column_name) < _cutoff_bindparam())


def _build_update_column(table_name: str, retention_column: str, set_column: str) -> sa.Update:
    """Build `UPDATE ... SET <set_column> = :new_value WHERE <retention_column> < :cutoff`.
    Every due row gets the same value, so no primary key or per-row read is needed."""
    table = sa.table(table_name, sa.column(retention_column), sa.column(set_column))
    return (
        sa.update(table)
        .where(sa.column(retention_column) < _cutoff_bindparam())
        .values({set_column: sa.bindparam("new_value")})
    )


def _get_columns_referenced_by_check_constraints(
    inspector: sa.Inspector, table_name: str, column_names: set[str]
) -> set[str]:
    # SQLAlchemy's Inspector doesn't map a CHECK constraint to the columns it references, so this
    # searches the constraint's SQL for each column name as a whole word. Doppelt-Scala uses the
    # same heuristic for SQLite.
    referenced: set[str] = set()
    for constraint in inspector.get_check_constraints(table_name):
        sqltext = constraint.get("sqltext") or ""
        for name in column_names:
            if re.search(rf"\b{re.escape(name)}\b", sqltext):
                referenced.add(name)
    return referenced


def _get_single_column_unique_columns(inspector: sa.Inspector, table_name: str) -> set[str]:
    """Column names covered by a single-column UNIQUE constraint, unique index, or the primary
    key. A multi-column unique isn't treated as unique here: masking a value in one would require
    knowing the other columns' values too, which Doppelt doesn't attempt."""
    unique: set[str] = set()
    pk_columns = inspector.get_pk_constraint(table_name).get("constrained_columns") or []
    if len(pk_columns) == 1:
        unique.add(pk_columns[0])
    for constraint in inspector.get_unique_constraints(table_name):
        columns = constraint.get("column_names") or []
        if len(columns) == 1:
            unique.add(columns[0])
    for index in inspector.get_indexes(table_name):
        # An index entry is `None` when it's an expression, such as `lower(email)`, not a column.
        index_columns = index.get("column_names") or []
        if index.get("unique") and len(index_columns) == 1 and index_columns[0] is not None:
            unique.add(index_columns[0])
    return unique


def _reflect_length_limit(
    column_type: sa.types.TypeEngine, category: ColumnCategory, dialect: sa.Dialect
) -> LengthLimit:
    """Find the maximum length of a column's values.

    Args:
        column_type: The column's reflected type.
        category: The column's category. Only text and binary columns can have a length limit.
        dialect: The database's SQLAlchemy dialect.

    Returns:
        The length declared in the type, as in `VARCHAR(30)`. For MySQL and MariaDB, a type
        without a declared length can still have a fixed one, as TEXT does.
    """
    match category:
        case ColumnCategory.TEXT:
            declared_unit = LengthUnit.CHARACTERS
        case ColumnCategory.BINARY:
            declared_unit = LengthUnit.BYTES
        case _:
            return NoLengthLimit()
    column_type_name = column_type.compile(dialect=dialect)
    # SQLAlchemy's string and binary types, and the dialect types built on them, expose `length`.
    declared_length = getattr(column_type, "length", None)
    if declared_length is None:
        # The lookup is on the exact type, because MySQL's TEXT types don't inherit from each
        # other in a way that matches their sizes.
        type_max_length = _MYSQL_TYPE_MAX_LENGTHS.get(type(column_type))
        if dialect.name in ("mysql", "mariadb") and type_max_length is not None:
            return EnforcedLengthLimit(type_max_length, LengthUnit.BYTES, column_type_name)
        return NoLengthLimit()
    match dialect.name:
        case "sqlite":
            # SQLite accepts a declared length but stores longer values whole.
            return UnenforcedLengthLimit(declared_length, column_type_name)
        case "postgresql" if isinstance(column_type, sa.CHAR):
            # PostgreSQL pads a CHAR(n) value with spaces, and returns them on read.
            return PaddedLengthLimit(declared_length, LengthUnit.CHARACTERS, column_type_name)
        case "mysql" | "mariadb" if isinstance(column_type, sa.BINARY):
            # MySQL pads a BINARY(n) value with zero bytes, and returns them on read. It strips
            # the spaces that pad a CHAR(n) value, so CHAR(n) isn't padded here.
            return PaddedLengthLimit(declared_length, LengthUnit.BYTES, column_type_name)
        case _:
            return EnforcedLengthLimit(declared_length, declared_unit, column_type_name)


def _classify_column_type(column_type: sa.types.TypeEngine) -> ColumnCategory:
    """Categorize a reflected column type into a `ColumnCategory`.

    Order matters: `Enum`, `Uuid`, and `Boolean` are (or can be) `String`/`Integer` subtypes in
    SQLAlchemy or its dialects, so they must be checked before the generic string/numeric
    fallback, or they'd be misclassified.
    """
    if isinstance(column_type, sa.Enum):
        return ColumnCategory.ENUM
    if isinstance(column_type, (sa.Uuid, postgresql.UUID)):
        return ColumnCategory.UUID
    if isinstance(column_type, postgresql.HSTORE):
        return ColumnCategory.HSTORE
    if isinstance(column_type, sa.JSON):  # covers postgresql.JSON/JSONB and mysql.JSON too
        return ColumnCategory.JSON
    if isinstance(column_type, (sa.LargeBinary, mysql.VARBINARY, mysql.BINARY)):
        return ColumnCategory.BINARY
    if isinstance(column_type, sa.Boolean):
        return ColumnCategory.BOOLEAN
    if isinstance(column_type, sa.Integer):
        return ColumnCategory.INTEGER
    if isinstance(column_type, sa.Numeric):  # covers Float and Numeric/Decimal
        return ColumnCategory.NUMERIC
    if isinstance(column_type, sa.DateTime):
        return ColumnCategory.TIMESTAMP
    if isinstance(column_type, (sa.String, sa.Text)):
        return ColumnCategory.TEXT
    return ColumnCategory.OTHER
