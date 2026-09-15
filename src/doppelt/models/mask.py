from __future__ import annotations

from abc import ABC
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Any
from uuid import UUID

from doppelt.models.column_info import ColumnCategory, ColumnInfo

_EMPTY_VALUES: Mapping[ColumnCategory, Any] = MappingProxyType(
    {
        ColumnCategory.TEXT: "",
        ColumnCategory.INTEGER: 0,
        ColumnCategory.NUMERIC: 0,
        ColumnCategory.BOOLEAN: False,
        ColumnCategory.TIMESTAMP: datetime(1970, 1, 1),  # noqa: DTZ001 - naive to match naive columns
        ColumnCategory.UUID: UUID(int=0),
    }
)

_MASK_SUPPORTED_CATEGORIES = frozenset(
    {
        ColumnCategory.TEXT,
        ColumnCategory.INTEGER,
        ColumnCategory.NUMERIC,
        ColumnCategory.BOOLEAN,
        ColumnCategory.TIMESTAMP,
        ColumnCategory.UUID,
        ColumnCategory.ENUM,
    }
)


class MaskStrategy(ABC):
    """How `mask` replaces a column's value. It is exactly one of `null`, `empty`, `literal` or
    `partial`.

    Each variant's `compute` takes different arguments. Some need the column's current value,
    some its category, and some neither. For that reason `compute` isn't an abstract method here,
    and `MaskColumnPlan.compute_update` passes each variant its own arguments.

    `str()` of a variant gives it back as the config file writes it, which `parse` accepts.
    """

    @classmethod
    def parse(cls, raw: str | None) -> MaskStrategy:
        """Parse a policy's `mask:` value.

        Args:
            raw: The value as written in the config file. `None` stands for `mask: null`.

        Returns:
            The mask the value describes.

        Raises:
            ValueError: The value isn't a known mask or its syntax is wrong.
        """
        if raw is None:
            return NullMask()
        if raw == "empty":
            return EmptyMask()
        if raw == "hash":
            # Hashing keeps a value linkable, so it isn't a mask. It has a strategy of its own.
            raise ValueError(
                "invalid mask strategy 'hash': use `strategy: hash` with an `hmac_key` instead"
            )
        if raw.startswith("literal:"):
            return LiteralMask(value=raw[len("literal:") :])
        if raw.startswith("partial:"):
            return PartialMask.parse_partial(raw)
        raise ValueError(
            f"invalid mask strategy {raw!r}: expected null, empty, literal:<value>, or "
            "partial:<keep_first>:<keep_last>:<replacement_char>"
        )

    @property
    def requires_primary_key(self) -> bool:
        """Whether the policy needs `primary_key` to apply this mask.

        `partial` computes the new value from the row's current value. That can't be done with one
        UPDATE that is portable across SQLite, PostgreSQL and MySQL, so each due row is read,
        masked, and written back by its primary key. The other masks write a constant to all due
        rows in a single UPDATE.
        """
        match self:
            case PartialMask():
                return True
            case _:
                return False

    @property
    def is_text_only(self) -> bool:
        """Whether this mask can only be applied to text columns.

        `partial` always writes a string, which a column of another type can't hold.
        """
        match self:
            case PartialMask():
                return True
            case _:
                return False

    @property
    def fixed_length_value(self) -> str | None:
        """A value as long as every value this mask writes, or `None` if their length depends on
        the row or the mask writes NULL. It tells whether the mask's values fit in a column
        before any row is read."""
        match self:
            case LiteralMask():
                return self.value
            case EmptyMask():
                return ""
            case _:
                return None


@dataclass(frozen=True)
class NullMask(MaskStrategy):
    """`mask: null` sets the column to `NULL` on every due row."""

    def compute(self) -> Any:
        """Return the masked value, which is always `None`."""
        return None

    def __str__(self) -> str:
        return "null"


@dataclass(frozen=True)
class EmptyMask(MaskStrategy):
    """`mask: empty` sets the column to the empty value of its type, such as `""` for text or
    `0` for integers. Enum columns have no empty value and can't use this mask."""

    def compute(self, category: ColumnCategory) -> Any:
        """Return the empty value of a column of type `category`.

        Raises:
            ValueError: The column's type has no empty value.
        """
        return empty_value_for(category)

    def __str__(self) -> str:
        return "empty"


@dataclass(frozen=True)
class LiteralMask(MaskStrategy):
    """`mask: literal:<value>` writes `value` to every due row as it is written in the config
    file. It is always a `str`, and the database driver converts it to the column's type on
    write."""

    value: str

    def compute(self) -> str:
        """Return the masked value, which is always `value`."""
        return self.value

    def __str__(self) -> str:
        return f"literal:{self.value}"


@dataclass(frozen=True)
class PartialMask(MaskStrategy):
    """`mask: partial:<keep_first>:<keep_last>:<replacement_char>` redacts the middle of the
    column's current value. It keeps the first `keep_first` and the last `keep_last` characters,
    and replaces each character between them with `replacement_char`.

    Attributes:
        keep_first: Number of leading characters to leave untouched.
        keep_last: Number of trailing characters to leave untouched.
        replacement_char: The single character that replaces each redacted character.
    """

    keep_first: int
    keep_last: int
    replacement_char: str

    @classmethod
    def parse_partial(cls, raw: str) -> PartialMask:
        """Parse a `partial:<keep_first>:<keep_last>:<replacement_char>` mask.

        Raises:
            ValueError: The value doesn't follow that syntax.
        """
        parts = raw.split(":")
        if len(parts) != 4:
            raise ValueError(
                f"invalid mask strategy {raw!r}: expected "
                "'partial:<keep_first>:<keep_last>:<replacement_char>'"
            )
        _, keep_first_raw, keep_last_raw, replacement_char = parts
        # `isdecimal` rather than `isdigit`, because `isdigit` also accepts characters such as
        # "²" that `int` can't parse. `isdecimal` also rejects signs, so negatives fail here.
        if not keep_first_raw.isdecimal() or not keep_last_raw.isdecimal():
            raise ValueError(
                f"invalid mask strategy {raw!r}: <keep_first> and <keep_last> must be "
                "non-negative integers"
            )
        if len(replacement_char) != 1:
            raise ValueError(
                f"invalid mask strategy {raw!r}: <replacement_char> must be exactly one character"
            )
        return cls(
            keep_first=int(keep_first_raw),
            keep_last=int(keep_last_raw),
            replacement_char=replacement_char,
        )

    def compute(self, current_value: Any) -> str:
        """Redact the middle of `current_value`, read as text. `None` is read as the empty
        string.

        Returns:
            The redacted text, or the text unchanged if `keep_first` and `keep_last` together
            cover all of it.
        """
        text = "" if current_value is None else str(current_value)
        if self.keep_first + self.keep_last >= len(text):
            return text
        middle = self.replacement_char * (len(text) - self.keep_first - self.keep_last)
        return text[: self.keep_first] + middle + text[len(text) - self.keep_last :]

    def __str__(self) -> str:
        return f"partial:{self.keep_first}:{self.keep_last}:{self.replacement_char}"


def empty_value_for(category: ColumnCategory) -> Any:
    """Return the empty value `mask: empty` writes to a column of type `category`.

    Raises:
        ValueError: Columns of that type have no empty value.
    """
    if category not in _EMPTY_VALUES:
        raise ValueError(f"`empty` has no defined zero value for {category} columns")
    return _EMPTY_VALUES[category]


def check_mask_allowed(column_info: ColumnInfo, strategy: MaskStrategy) -> None:
    """Check that `strategy` can mask the column, given its type and constraints.

    Args:
        column_info: The column as reflected from the database.
        strategy: The mask configured for the column.

    Raises:
        ValueError: The column can't be masked at all, or not with `strategy`, for example
            because the masked value is longer than the column allows.
    """
    name = column_info.name
    if column_info.category not in _MASK_SUPPORTED_CATEGORIES:
        raise ValueError(f"cannot mask column {name!r}: column type does not support masking")
    if column_info.is_generated:
        raise ValueError(f"cannot mask column {name!r}: column is GENERATED ALWAYS (read-only)")
    if column_info.has_foreign_key and not column_info.nullable:
        raise ValueError(
            f"cannot mask column {name!r}: column is NOT NULL with a FOREIGN KEY constraint"
        )
    if strategy.is_text_only and column_info.category is not ColumnCategory.TEXT:
        raise ValueError(f"cannot mask column {name!r}: `partial` is only valid for text columns")
    if (fixed_length_value := strategy.fixed_length_value) is not None:
        column_info.length_limit.check_fits(fixed_length_value, name, "a masked value")
    if column_info.category is ColumnCategory.ENUM:
        # Enums have no empty value, so `empty` is rejected even on a nullable column. The checks
        # below this point only constrain NOT NULL columns.
        match strategy:
            case EmptyMask():
                raise ValueError(
                    f"cannot mask column {name!r}: `empty` has no defined zero value for enum "
                    "columns, use `literal:<member>` instead"
                )
            case _:
                pass
    if column_info.nullable:
        return

    if column_info.has_check:
        match strategy:
            case LiteralMask():
                return
            case _:
                raise ValueError(
                    f"cannot mask column {name!r}: column has a CHECK constraint, so only "
                    "`literal:<value>` is supported. Supply a value satisfying the CHECK yourself."
                )
    if column_info.category is ColumnCategory.BOOLEAN:
        match strategy:
            case EmptyMask() | LiteralMask():
                return
            case _:
                raise ValueError(
                    f"cannot mask column {name!r}: NOT NULL boolean columns only support "
                    "`empty` or `literal:<value>`"
                )
    if column_info.category is ColumnCategory.ENUM:
        match strategy:
            case LiteralMask(value):
                if column_info.enum_members is not None and value not in column_info.enum_members:
                    raise ValueError(
                        f"cannot mask column {name!r}: {value!r} is not a member of enum "
                        f"{list(column_info.enum_members)}"
                    )
                return
            case _:
                raise ValueError(
                    f"cannot mask column {name!r}: NOT NULL enum columns only support "
                    "`literal:<member>`"
                )
    if column_info.is_unique:
        match strategy:
            case LiteralMask() | PartialMask():
                return
            case _:
                raise ValueError(
                    f"cannot mask column {name!r}: NOT NULL UNIQUE columns only support "
                    "`literal` or `partial`"
                )
    match strategy:
        case NullMask():
            raise ValueError(f"cannot mask column {name!r}: column is NOT NULL")
        case _:
            return
