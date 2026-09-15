from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from doppelt.infra.notifier import Notifier
from doppelt.infra.table_repository import DueRows, TableRepository, make_engine
from doppelt.models.column_info import ColumnInfo, UnenforcedLengthLimit
from doppelt.models.column_plan import (
    ColumnPlan,
    EncryptColumnPlan,
    HashColumnPlan,
    MaskColumnPlan,
    build_column_plans,
    compute_column_updates,
)
from doppelt.models.config import (
    ColumnConfig,
    DeleteRowAction,
    NotificationConfig,
    Policy,
    SoftDeleteMark,
    SoftDeleteRowAction,
    TransformColumnsAction,
)
from doppelt.models.notifications import Notification
from doppelt.models.results import (
    ColumnsTransformed,
    Deleted,
    DueCount,
    Failed,
    Outcome,
    PolicyResult,
    SoftDeleted,
)
from doppelt.models.row_for_update import (
    BatchConflicted,
    BatchWritten,
    RowForUpdate,
    RowUpdate,
)


@dataclass(frozen=True)
class RowsSpec:
    """Which due rows to sample on a dry run.

    Attributes:
        limit: Maximum number of due rows to sample.
        offset: Number of due rows to skip before sampling.
    """

    limit: int
    offset: int

    @classmethod
    def parse(cls, raw: str) -> RowsSpec:
        """Parse the `N` or `OFFSET,N` grammar (non-negative integers) used by `--rows`.

        Args:
            raw: The text to parse, e.g. `"20"` or `"50,10"`.

        Returns:
            The parsed spec. `N` alone means an offset of 0.

        Raises:
            ValueError: If `raw` doesn't comply with the grammar.
        """
        if "," in raw:
            offset_text, _, limit_text = raw.partition(",")
        else:
            offset_text, limit_text = "0", raw

        if not offset_text.isdigit() or not limit_text.isdigit():
            raise ValueError(
                f"invalid --rows value {raw!r}: expected N or OFFSET,N with non-negative integers"
            )
        return cls(limit=int(limit_text), offset=int(offset_text))


class PolicyService:
    """Executes a single policy: connects to its database, computes its retention cutoff,
    applies its action to the due rows and sends its notification, if any.

    Args:
        policy: The policy to run.
        now: The current instant, used to compute the retention cutoff. Must be timezone-aware.
    """

    def __init__(self, policy: Policy, now: datetime) -> None:
        self._policy = policy
        self._now = now

    def execute(self, *, dry_run: bool, rows_spec: RowsSpec | None) -> PolicyResult:
        """Run this policy.

        Args:
            dry_run: Report due rows instead of applying `policy.action`.
            rows_spec: When set (dry-run only), also sample this many due rows.

        Returns:
            This policy's result. If anything fails (e.g. the connection can't be opened or the
            retention column doesn't exist), the error is returned as a `Failed` outcome instead
            of being raised, so one bad policy never aborts the other policies.
        """
        try:
            engine = make_engine(self._policy.connection)
            repository = TableRepository(engine, self._policy.table)
            column_infos = repository.reflect_columns()
            retention_column_info = self._find_retention_column_info(column_infos)
            cutoff = self._policy.retention.cutoff(
                retention_column_info.is_timezone_aware, self._now, self._policy.timezone
            )
            due_rows = repository.due_rows(self._policy.retention.column, cutoff)

            outcome: Outcome
            if dry_run:
                outcome = self._execute_dry(due_rows, column_infos, rows_spec)
            else:
                match self._policy.action:
                    case TransformColumnsAction(columns=column_configs):
                        outcome = self._execute_columns(due_rows, column_infos, column_configs)
                    case SoftDeleteRowAction(soft_delete_row=soft_delete_mark):
                        outcome = self._execute_soft_delete(due_rows, soft_delete_mark)
                    case DeleteRowAction():
                        outcome = self._execute_delete(due_rows)
                    case None:
                        # A notification-only policy never touches rows, so it just reports the
                        # due count, like a dry run.
                        outcome = self._execute_notify_only(due_rows)

            if self._policy.notification is not None:
                self._dispatch_notification_or_warn(
                    self._policy.notification, repository, cutoff, dry_run=dry_run
                )

            return PolicyResult(self._policy, outcome)
        except Exception as error:  # noqa: BLE001 - deliberately broad: isolate this policy's failure
            return PolicyResult(self._policy, Failed(str(error)))

    def _find_retention_column_info(self, column_infos: list[ColumnInfo]) -> ColumnInfo:
        """The retention column among `column_infos`.

        Raises:
            ValueError: If the table has no such column.
        """
        column = self._policy.retention.column
        retention_column_info = next((info for info in column_infos if info.name == column), None)
        if retention_column_info is None:
            raise ValueError(f"column {column!r} does not exist on table {self._policy.table!r}")
        return retention_column_info

    def _execute_dry(
        self, due_rows: DueRows, column_infos: list[ColumnInfo], rows_spec: RowsSpec | None
    ) -> DueCount:
        """Report this policy's due-row count without changing the database, plus a sampled-and-
        previewed page of due rows when `rows_spec` is given.

        If the policy transforms columns, their plans are built as in a real execution, so a
        column that can't be encrypted or masked fails the dry run even when no row is sampled.

        Args:
            due_rows: The policy's due rows.
            column_infos: The table's columns.
            rows_spec: When set, also fetch this page of due rows and, if the policy transforms
                columns, preview what `encrypt`/`mask` would write to them.

        Returns:
            How many rows are due, and the previewed rows if `rows_spec` is given.
        """
        match self._policy.action:
            case TransformColumnsAction(columns=column_configs):
                plans = self._build_column_plans(column_infos, column_configs)
            case _:
                plans = []

        due_count = due_rows.count()

        previewed_rows: list[dict] | None = None
        if rows_spec is not None:
            sampled_rows = due_rows.fetch_page(rows_spec.limit, rows_spec.offset)
            previewed_rows = [{**row, **compute_column_updates(plans, row)} for row in sampled_rows]

        return DueCount(count=due_count, rows=previewed_rows)

    def _execute_notify_only(self, due_rows: DueRows) -> DueCount:
        return DueCount(count=due_rows.count())

    def _dispatch_notification_or_warn(
        self,
        notification_config: NotificationConfig,
        repository: TableRepository,
        cutoff: datetime,
        *,
        dry_run: bool,
    ) -> None:
        """Send this policy's notification, reporting how many rows are due.

        A notification can be set to fire ahead of time (e.g. `when: "7 days before"`). In that
        case the reported count also includes the rows that will become due within those 7 days.

        This method never raises. If sending fails (unknown channel, network error, ...), a
        warning is printed instead, so a broken notification never affects the policy's action.

        Args:
            notification_config: The policy's notification.
            repository: Access to the policy's table.
            cutoff: Rows whose retention column is older than this are due.
            dry_run: Whether this is a dry run, forwarded in the notification.
        """
        try:
            notification_cutoff = cutoff + notification_config.when.lead_delta

            due_count = repository.due_rows(
                self._policy.retention.column, notification_cutoff
            ).count()

            notification = Notification(
                table=self._policy.table,
                due_count=due_count,
                timing=notification_config.when.description,
                dry_run=dry_run,
                timestamp=self._now,
            )
            Notifier.for_channel(notification_config.channel).send(notification)
        except Exception as error:  # noqa: BLE001 - deliberately broad: must never affect the action
            print(
                f"Warning: notification failed for policy on table '{self._policy.table}': {error}",
                file=sys.stderr,
            )

    def _execute_delete(self, due_rows: DueRows) -> Deleted:
        return Deleted(count=due_rows.delete())

    def _execute_soft_delete(
        self, due_rows: DueRows, soft_delete_mark: SoftDeleteMark
    ) -> SoftDeleted:
        soft_deleted_count = due_rows.update([(soft_delete_mark.column, soft_delete_mark.value)])
        return SoftDeleted(count=soft_deleted_count)

    def _execute_columns(
        self,
        due_rows: DueRows,
        column_infos: list[ColumnInfo],
        column_configs: Mapping[str, ColumnConfig],
    ) -> ColumnsTransformed:
        """Runs every configured column action (`encrypt`, `hash` and `mask`) against this
        policy's due rows.

        Args:
            due_rows: The policy's due rows.
            column_infos: The table's columns.
            column_configs: The policy's configured column actions, by column name.

        Returns:
            How many rows were encrypted, how many were hashed and how many were masked.
        """
        plans = self._build_column_plans(column_infos, column_configs)

        # Columns are processed in two passes, grouped by how their new value is computed. Within
        # each pass, columns keep the order in which they were declared.
        # - Encryption, hashing and `partial` masks depend on each row's current value, so due
        #   rows are read and written back individually.
        # - `null`/`empty`/`literal` masks write a constant, so one UPDATE covers all due rows.
        fetch_and_write_plans = [plan for plan in plans if plan.requires_fetch_then_write]

        encrypt_plans = [plan for plan in plans if isinstance(plan, EncryptColumnPlan)]
        hash_plans = [plan for plan in plans if isinstance(plan, HashColumnPlan)]
        mask_plans = [plan for plan in plans if isinstance(plan, MaskColumnPlan)]
        # Encryption and hashing always read the row first, so only masks can write a constant.
        cutoff_update_plans = [plan for plan in mask_plans if not plan.requires_fetch_then_write]

        encrypted_count = 0
        hashed_count = 0
        masked_count = 0

        if fetch_and_write_plans:
            encrypted_count, hashed_count, masked_count = self._execute_fetch_and_write(
                due_rows, fetch_and_write_plans
            )

        if cutoff_update_plans:
            rowcount = self._execute_cutoff_update(due_rows, cutoff_update_plans)
            # Both passes mask every due row, but the first pass doesn't count the rows that it
            # writes no column of, or that are deleted or no longer due by the time it writes
            # them. The larger count is then the number of masked rows.
            masked_count = max(masked_count, rowcount)

        return ColumnsTransformed(
            encrypted_count=encrypted_count if encrypt_plans else None,
            hashed_count=hashed_count if hash_plans else None,
            masked_count=masked_count if mask_plans else None,
        )

    # --- Helpers for the `columns` action (encrypt/hash/mask) -----------------------------------
    #
    # `delete_row` and `soft_delete_row` run as a single SQL statement, with no preparation.
    # `columns` needs preparation first: it checks the table's columns to make sure that every
    # configured column exists and has a type that suits its strategy, and it loads the
    # encryption and HMAC keys. The methods below do that preparation and then write the new
    # values.

    def _build_column_plans(
        self, column_infos: list[ColumnInfo], column_configs: Mapping[str, ColumnConfig]
    ) -> list[ColumnPlan]:
        """Builds each configured column's plan, in the order the columns were declared.

        A warning is printed for each column whose declared length the database doesn't
        enforce, if the values written to it can be longer than declared. That is always the
        case for encrypted values, and for hashed values in a column shorter than they are.

        Args:
            column_infos: The table's columns.
            column_configs: The policy's configured column actions, by column name.

        Raises:
            ValueError: If a column doesn't exist or its type doesn't suit its action.
        """
        plans = build_column_plans(column_configs, self._policy.table, column_infos)
        for plan in plans:
            match plan:
                case EncryptColumnPlan(length_limit=UnenforcedLengthLimit() as length_limit):
                    _warn_unenforced_length_limit(plan.name, length_limit, "Encrypted values")
                case HashColumnPlan(length_limit=UnenforcedLengthLimit() as length_limit) if (
                    not length_limit.fits(plan.hmac_key.hash_value(""))
                ):
                    _warn_unenforced_length_limit(plan.name, length_limit, "Hashed values")
                case MaskColumnPlan(length_limit=UnenforcedLengthLimit() as length_limit) if (
                    fixed_length_value := plan.column_config.mask.fixed_length_value
                ) is not None and not length_limit.fits(fixed_length_value):
                    _warn_unenforced_length_limit(plan.name, length_limit, "Masked values")
                case _:
                    pass
        return plans

    def _execute_fetch_and_write(
        self,
        due_rows: DueRows,
        plans: list[ColumnPlan],
    ) -> tuple[int, int, int]:
        """Runs the locked fetch-then-write pass for `plans` (encrypted, hashed and `partial`
        masked columns): reads every due row's current values, computes each plan's new value, and
        writes the rows back. Rows that need the same set of columns written are updated together
        in one transaction.

        Args:
            due_rows: The policy's due rows.
            plans: The column plans to apply.

        Returns:
            `(encrypted_count, hashed_count, masked_count)`: how many rows had at least one column
            of each kind written.

        Raises:
            ValueError: If another process modified a row's columns while it was being processed.
        """
        primary_key = self._policy.primary_key
        # Loading the config rejects a policy whose columns read each row without a
        # `primary_key`, so these plans always have one.
        assert primary_key is not None
        column_names = [plan.name for plan in plans]

        rows_for_update = due_rows.fetch_for_update(primary_key, column_names)
        _warn_values_written_with_other_keys(plans, rows_for_update.rows)

        row_updates: list[RowUpdate] = [
            row_update
            for row in rows_for_update.rows
            if (row_update := row.compute_update(plans)) is not None
        ]

        # Group by which columns actually change: a fresh row needing every column written has a
        # different SET clause than a partially-encrypted row needing only one column.
        groups: dict[tuple[str, ...], list[RowUpdate]] = {}
        for row_update in row_updates:
            key = tuple(sorted(row_update.new_values))
            groups.setdefault(key, []).append(row_update)

        encrypt_columns = {plan.name for plan in plans if isinstance(plan, EncryptColumnPlan)}
        hash_columns = {plan.name for plan in plans if isinstance(plan, HashColumnPlan)}
        mask_columns = {plan.name for plan in plans if isinstance(plan, MaskColumnPlan)}
        encrypted_count = 0
        hashed_count = 0
        masked_count = 0
        # TODO: Cap how many rows go into each `DueRows.write`. Today a group holds every
        #  due row, and on MySQL a large enough group locks the whole table instead of just the
        #  group's rows: past roughly 30,000 due rows, or 13,000 with a two-column key (about 300
        #  and 700 bytes per key against the default 8 MiB `range_optimizer_max_mem_size`), MySQL
        #  drops the primary key lookup and scans the table under `FOR UPDATE`. It does the same
        #  when the group covers a large share of the table. Every other writer then waits until
        #  the batch commits.
        #  `tests/test_mysql_lock_plan.py` shows this happening.
        for group in groups.values():
            match due_rows.write(rows_for_update, group):
                case BatchConflicted(conflicted_key=conflicted_key):
                    raise ValueError(
                        f"row {_describe_key(primary_key, conflicted_key)}: columns modified "
                        "concurrently; aborting"
                    )
                case BatchWritten() as batch_written:
                    for key_values in batch_written.not_found_keys:
                        print(
                            f"Warning: row {_describe_key(primary_key, key_values)} deleted before "
                            "processing; skipping",
                            file=sys.stderr,
                        )
                    for key_values in batch_written.no_longer_due_keys:
                        print(
                            f"Warning: row {_describe_key(primary_key, key_values)} no longer due; "
                            "skipping",
                            file=sys.stderr,
                        )
                    skipped = {*batch_written.not_found_keys, *batch_written.no_longer_due_keys}
                    matched = [
                        row_update for row_update in group if row_update.key_values not in skipped
                    ]
                    encrypted_count += sum(
                        1
                        for row_update in matched
                        if any(column in encrypt_columns for column in row_update.new_values)
                    )
                    hashed_count += sum(
                        1
                        for row_update in matched
                        if any(column in hash_columns for column in row_update.new_values)
                    )
                    masked_count += sum(
                        1
                        for row_update in matched
                        if any(column in mask_columns for column in row_update.new_values)
                    )

        return encrypted_count, hashed_count, masked_count

    def _execute_cutoff_update(self, due_rows: DueRows, plans: list[MaskColumnPlan]) -> int:
        """Writes the constant value of each of `plans` (`null`/`empty`/`literal` mask strategies)
        to every due row with a single UPDATE. Rows don't need to be read first, so no
        `primary_key` is needed.

        Args:
            due_rows: The policy's due rows.
            plans: The mask plans to apply.

        Returns:
            The number of rows updated.
        """
        sets = [(plan.name, plan.compute_update(None).value) for plan in plans]
        return due_rows.update(sets)


def _warn_unenforced_length_limit(
    column_name: str, length_limit: UnenforcedLengthLimit, value_description: str
) -> None:
    """Warn that values longer than a column's declared length are stored whole, because the
    database doesn't enforce it.

    Args:
        column_name: The column's name.
        length_limit: The column's declared length limit.
        value_description: What is written to the column, such as "Encrypted values".
    """
    print(
        f"Warning: column {column_name!r} is {length_limit.column_type}, but the database "
        f"doesn't enforce its length of {length_limit.max_length}. {value_description} longer "
        "than that are stored whole.",
        file=sys.stderr,
    )


def _warn_values_written_with_other_keys(
    plans: list[ColumnPlan], rows: Sequence[RowForUpdate]
) -> None:
    """Warn about each column whose values in `rows` were encrypted or hashed with a key other
    than the one its plan uses, which happens after the key is rotated. Those values are left as
    they are, so the warning is the only sign of them.

    Args:
        plans: The plans of the columns to check.
        rows: The due rows, as read for update.
    """
    for plan in plans:
        match plan:
            case EncryptColumnPlan():
                written = "encrypted"
            case HashColumnPlan():
                written = "hashed"
            case MaskColumnPlan():
                continue
        other_key_ids = [
            key_id
            for row in rows
            if (key_id := plan.find_other_key_id(row.values[plan.name])) is not None
        ]
        if other_key_ids:
            distinct_key_ids = ", ".join(dict.fromkeys(other_key_ids))
            values = "value" if len(other_key_ids) == 1 else "values"
            print(
                f"Warning: column {plan.name!r} has {len(other_key_ids)} {values} {written} with "
                f"another key ({distinct_key_ids}). They are left as they are.",
                file=sys.stderr,
            )


def _describe_key(primary_key: tuple[str, ...], key_values: tuple[Any, ...]) -> str:
    """A row's key for messages, e.g. `(tenant_id=1, id=7)`."""
    pairs = ", ".join(
        f"{column}={value!r}" for column, value in zip(primary_key, key_values, strict=True)
    )
    return f"({pairs})"
