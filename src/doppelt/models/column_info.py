from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class ColumnCategory(StrEnum):
    """A reflected column's shape, as classified by `infra.table_repository` from its
    SQLAlchemy type — the taxonomy both `encrypt` (storage-envelope choice) and `mask`
    (redaction-rule choice) draw their own supported subset from."""

    TEXT = "text"
    BINARY = "binary"
    JSON = "json"
    HSTORE = "hstore"
    INTEGER = "integer"
    NUMERIC = "numeric"
    BOOLEAN = "boolean"
    TIMESTAMP = "timestamp"
    UUID = "uuid"
    ENUM = "enum"
    OTHER = "other"


class LengthUnit(StrEnum):
    """What a column's maximum length counts. `VARCHAR(n)` counts characters, while binary
    columns and MySQL's TEXT types count bytes."""

    CHARACTERS = "characters"
    BYTES = "bytes"

    def measure(self, value: str | bytes) -> int:
        """Measure the length of a value in this unit.

        Text is measured in bytes as UTF-8. A database that stores the column in a single-byte
        character set needs fewer bytes, so the measured length is never too short.

        Args:
            value: A text or binary value.

        Returns:
            The value's length.
        """
        match value:
            case str() if self is LengthUnit.BYTES:
                return len(value.encode("utf-8"))
            case _:
                return len(value)


@dataclass(frozen=True)
class NoLengthLimit:
    """The column's values have no length limit that Doppelt knows of."""

    def check_fits(self, value: str | bytes, column_name: str, value_description: str) -> None:
        """Check that a value fits in the column, which is always the case."""


@dataclass(frozen=True)
class EnforcedLengthLimit:
    """The column's values have a maximum length, and the database rejects or truncates a longer
    value.

    Attributes:
        max_length: The maximum length, in `unit`.
        unit: What the maximum length counts.
        column_type: The column's type as the database reports it, such as `VARCHAR(30)` or
            `TINYTEXT`, for messages.
    """

    max_length: int
    unit: LengthUnit
    column_type: str

    def check_fits(self, value: str | bytes, column_name: str, value_description: str) -> None:
        """Check that a value fits in the column.

        Args:
            value: The value to write to the column.
            column_name: The column's name, for the error message.
            value_description: What the value is, such as "an encrypted value", for the error
                message.

        Raises:
            ValueError: The value is longer than the column allows.
        """
        _check_fits(self, value, column_name, value_description)


@dataclass(frozen=True)
class PaddedLengthLimit:
    """The column's values have a fixed length. The database pads a shorter value to that length,
    and returns the padding when the value is read, as PostgreSQL does with `CHAR(n)` and MySQL
    with `BINARY(n)`.

    Attributes:
        max_length: The length every value is padded to, in `unit`.
        unit: What the length counts.
        column_type: The column's type as the database reports it, such as `CHAR(100)`, for
            messages.
    """

    max_length: int
    unit: LengthUnit
    column_type: str

    def check_fits(self, value: str | bytes, column_name: str, value_description: str) -> None:
        """Check that a value fits in the column.

        Args:
            value: The value to write to the column.
            column_name: The column's name, for the error message.
            value_description: What the value is, such as "a masked value", for the error
                message.

        Raises:
            ValueError: The value is longer than the column allows.
        """
        _check_fits(self, value, column_name, value_description)


@dataclass(frozen=True)
class UnenforcedLengthLimit:
    """The column declares a maximum length, but the database stores a longer value whole, as
    SQLite does.

    Attributes:
        max_length: The declared maximum length, in characters.
        column_type: The column's type as declared, such as `VARCHAR(30)`, for messages.
    """

    max_length: int
    column_type: str

    def check_fits(self, value: str | bytes, column_name: str, value_description: str) -> None:
        """Check that a value fits in the column, which is always the case, because the database
        stores it whole."""

    def fits(self, value: str | bytes) -> bool:
        """Whether a value is within the declared maximum length.

        Args:
            value: A value written to the column.
        """
        return len(value) <= self.max_length


# The maximum length of a column's values.
LengthLimit = NoLengthLimit | EnforcedLengthLimit | PaddedLengthLimit | UnenforcedLengthLimit


def _check_fits(
    length_limit: EnforcedLengthLimit | PaddedLengthLimit,
    value: str | bytes,
    column_name: str,
    value_description: str,
) -> None:
    """Check that a value fits in a column whose database rejects or truncates a longer value.

    Raises:
        ValueError: The value is longer than the column allows.
    """
    length = length_limit.unit.measure(value)
    if length > length_limit.max_length:
        raise ValueError(
            f"{value_description} of {length} {length_limit.unit} does not fit in column "
            f"{column_name!r}, which is {length_limit.column_type} and holds at most "
            f"{length_limit.max_length} {length_limit.unit}"
        )


@dataclass(frozen=True)
class ColumnInfo:
    """One column's reflected shape. Used to compute the retention cutoff and to decide whether
    an `encrypt` or `mask` action may be applied to the column.

    Attributes:
        is_timezone_aware: Whether the column stores a timezone with each timestamp (e.g.
            PostgreSQL's `TIMESTAMP WITH TIME ZONE`). If it doesn't, the policy's `timezone`
            setting is needed to interpret its values. Always `False` for non-timestamp columns.
        length_limit: The maximum length of the column's values. Always `NoLengthLimit` for
            columns that are neither text nor binary.
    """

    name: str
    category: ColumnCategory
    is_timezone_aware: bool
    is_generated: bool
    has_foreign_key: bool
    has_check: bool
    is_primary_key: bool
    nullable: bool
    is_unique: bool
    enum_members: tuple[str, ...] | None
    length_limit: LengthLimit
