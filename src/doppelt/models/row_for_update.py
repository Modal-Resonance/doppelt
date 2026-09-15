from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from doppelt.models.column_plan import ColumnPlan, compute_column_updates


@dataclass(frozen=True)
class RowForUpdate:
    """A due row read so that new values can be computed from its current ones and written back
    with `DueRows.write`.

    Attributes:
        key_values: The row's primary key values, one per primary key column, in the order the
            policy declares them. A single-column key is a one-element tuple.
        values: The row's column values as they were read, by column name. Each value has the
            type the database driver returns, such as `str` for a TEXT column and `bytes` for a
            BYTEA or BLOB column.
    """

    key_values: tuple[Any, ...]
    values: Mapping[str, Any]

    def compute_update(self, plans: list[ColumnPlan]) -> RowUpdate | None:
        """Compute what `plans` write to this row, given its current values.

        Returns:
            The update to write, or `None` if no column changes. This happens, for example, when
            every column to encrypt is already encrypted.
        """
        column_updates = compute_column_updates(plans, self.values)
        if not column_updates:
            return None
        return RowUpdate(
            key_values=self.key_values, old_values=self.values, new_values=column_updates
        )


@dataclass(frozen=True)
class RowsForUpdate:
    """The due rows read so that new values can be computed from their current ones and written
    back with `DueRows.write`.

    Attributes:
        primary_key: The columns that together identify each row, in the same order as each
            row's `RowForUpdate.key_values`.
        rows: The rows that were read, one per due row.
    """

    primary_key: tuple[str, ...]
    rows: tuple[RowForUpdate, ...]


@dataclass(frozen=True)
class RowUpdate:
    """New values to write to a row that was read for update.

    Attributes:
        key_values: The row's primary key values, as in `RowForUpdate.key_values`.
        old_values: The value of every column the policy writes, as it was read, by column name.
            The row must still hold all of them when the update is written, or another process
            changed it in between.
        new_values: The new value of each column that changes, by column name. Its columns are
            a subset of `old_values`'s columns.
    """

    key_values: tuple[Any, ...]
    old_values: Mapping[str, Any]
    new_values: Mapping[str, Any]


@dataclass(frozen=True)
class BatchWritten:
    """A batch of row updates that was written. Rows are identified by their
    `RowForUpdate.key_values`.

    Attributes:
        updated_count: How many rows were written.
        not_found_keys: Rows that were deleted after they were read. They are skipped.
        no_longer_due_keys: Rows that were due when they were read but not when they were written,
            because another process changed their retention column in between. They are left
            as they are.
    """

    updated_count: int
    not_found_keys: tuple[tuple[Any, ...], ...]
    no_longer_due_keys: tuple[tuple[Any, ...], ...]


@dataclass(frozen=True)
class BatchConflicted:
    """A batch of row updates that was not written at all, because another process had changed
    one of its rows after it was read.

    Attributes:
        conflicted_key: The `RowForUpdate.key_values` of the first row found changed.
    """

    conflicted_key: tuple[Any, ...]


BatchWriteResult = BatchWritten | BatchConflicted
