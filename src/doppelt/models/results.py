from __future__ import annotations

from dataclasses import dataclass

from doppelt.models.config import Policy


@dataclass(frozen=True)
class Deleted:
    """A `delete_row` policy's outcome.

    Attributes:
        count: How many due rows were deleted.
    """

    count: int


@dataclass(frozen=True)
class SoftDeleted:
    """A `soft_delete_row` policy's outcome.

    Attributes:
        count: How many due rows were marked as deleted.
    """

    count: int


@dataclass(frozen=True)
class ColumnsTransformed:
    """A `columns` policy's outcome.

    A policy can encrypt, hash and mask columns at once, so it reports a count for each kind of
    column action.

    Attributes:
        encrypted_count: How many due rows had their columns encrypted, or `None` when the policy
            encrypts no column. Rows whose values were already encrypted aren't counted.
        hashed_count: How many due rows had their columns hashed, or `None` when the policy hashes
            no column. Rows whose values were already hashed aren't counted.
        masked_count: How many due rows had their columns masked, or `None` when the policy masks
            no column.
    """

    encrypted_count: int | None
    hashed_count: int | None
    masked_count: int | None


@dataclass(frozen=True)
class DueCount:
    """The outcome of a dry run, or of a policy that only sends a notification.

    Attributes:
        count: How many rows are due.
        rows: The due rows sampled with `execute --dry-run --rows`, or `None` when no rows were
            asked for. Each row maps column names to values. When the policy encrypts or masks
            columns, those columns hold the value the policy would write instead of the stored
            one.
    """

    count: int
    rows: list[dict] | None = None


@dataclass(frozen=True)
class Failed:
    """The outcome of a policy whose execution raised an error.

    Attributes:
        message: The error's message.
    """

    message: str


Outcome = Deleted | SoftDeleted | ColumnsTransformed | DueCount | Failed


@dataclass(frozen=True)
class PolicyResult:
    """What executing a policy did.

    Attributes:
        policy: The executed policy.
        outcome: What happened to the policy's due rows, or the error that stopped it.
    """

    policy: Policy
    outcome: Outcome
