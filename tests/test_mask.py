from __future__ import annotations

import pytest

from doppelt.models.column_info import (
    ColumnCategory,
    ColumnInfo,
    EnforcedLengthLimit,
    LengthUnit,
    NoLengthLimit,
)
from doppelt.models.mask import (
    EmptyMask,
    LiteralMask,
    MaskStrategy,
    NullMask,
    PartialMask,
    check_mask_allowed,
    empty_value_for,
)


def test_parse_null() -> None:
    assert MaskStrategy.parse(None) == NullMask()


def test_parse_empty() -> None:
    assert MaskStrategy.parse("empty") == EmptyMask()


def test_parse_hash_points_to_the_hash_strategy() -> None:
    with pytest.raises(ValueError, match="use `strategy: hash` with an `hmac_key`"):
        MaskStrategy.parse("hash")


def test_parse_literal() -> None:
    assert MaskStrategy.parse("literal:REMOVED") == LiteralMask(value="REMOVED")


def test_parse_literal_with_colon_in_value() -> None:
    assert MaskStrategy.parse("literal:a:b:c") == LiteralMask(value="a:b:c")


def test_parse_partial() -> None:
    assert MaskStrategy.parse("partial:0:4:*") == PartialMask(
        keep_first=0, keep_last=4, replacement_char="*"
    )


def test_parse_partial_rejects_wrong_arity() -> None:
    with pytest.raises(ValueError, match="expected 'partial:"):
        MaskStrategy.parse("partial:0:4")


def test_parse_partial_rejects_non_integer_counts() -> None:
    with pytest.raises(ValueError, match="non-negative integers"):
        MaskStrategy.parse("partial:a:4:*")


def test_parse_partial_rejects_multi_char_replacement() -> None:
    with pytest.raises(ValueError, match="exactly one character"):
        MaskStrategy.parse("partial:0:4:**")


def test_parse_rejects_unknown_strategy() -> None:
    with pytest.raises(ValueError, match="invalid mask strategy"):
        MaskStrategy.parse("scramble")


@pytest.mark.parametrize(
    ("strategy", "expected"),
    [
        (NullMask(), False),
        (EmptyMask(), False),
        (LiteralMask("x"), False),
        (PartialMask(0, 4, "*"), True),
    ],
)
def test_requires_primary_key(strategy, expected) -> None:
    assert strategy.requires_primary_key is expected
    assert strategy.is_text_only is expected


def test_compute_null_always_returns_none() -> None:
    assert NullMask().compute() is None


@pytest.mark.parametrize(
    ("category", "expected"),
    [("text", ""), ("integer", 0), ("numeric", 0), ("boolean", False)],
)
def test_compute_empty_by_category(category, expected) -> None:
    assert EmptyMask().compute(category) == expected


def test_empty_value_for_unknown_category_raises() -> None:
    with pytest.raises(ValueError, match="no defined zero value"):
        # A category without a zero value is what this test checks, so the wrong type is expected.
        empty_value_for("enum")  # type: ignore[arg-type]


def test_compute_literal_ignores_current_value() -> None:
    assert LiteralMask("REMOVED").compute() == "REMOVED"


def test_compute_partial_keeps_last_n_chars() -> None:
    strategy = PartialMask(keep_first=0, keep_last=4, replacement_char="*")
    assert strategy.compute("John Smith") == "******mith"


def test_compute_partial_keeps_first_and_last() -> None:
    strategy = PartialMask(keep_first=2, keep_last=2, replacement_char="*")
    assert strategy.compute("abcdefgh") == "ab****gh"


def test_compute_partial_on_null_yields_empty_string() -> None:
    strategy = PartialMask(keep_first=0, keep_last=4, replacement_char="*")
    assert strategy.compute(None) == ""


def test_compute_partial_keep_counts_exceeding_length_is_a_no_op() -> None:
    strategy = PartialMask(keep_first=10, keep_last=10, replacement_char="*")
    assert strategy.compute("short") == "short"


def test_nullable_enum_column_rejects_empty_mask() -> None:
    # `empty_value_for` has no zero value for ENUM (see
    # test_empty_value_for_unknown_category_raises above); check_mask_allowed must reject
    # `mask: empty` on an enum column at validation time, before any row is touched — a nullable
    # enum column must not be treated differently from a NOT NULL one for this strategy.
    info = ColumnInfo(
        name="status",
        category=ColumnCategory.ENUM,
        is_timezone_aware=False,
        nullable=True,
        is_generated=False,
        has_foreign_key=False,
        has_check=False,
        is_primary_key=False,
        is_unique=False,
        enum_members=("active", "inactive"),
        length_limit=NoLengthLimit(),
    )
    with pytest.raises(ValueError, match="enum"):
        check_mask_allowed(info, EmptyMask())


_SHORT_TEXT_COLUMN_INFO = ColumnInfo(
    name="email",
    category=ColumnCategory.TEXT,
    is_timezone_aware=False,
    nullable=True,
    is_generated=False,
    has_foreign_key=False,
    has_check=False,
    is_primary_key=False,
    is_unique=False,
    enum_members=None,
    length_limit=EnforcedLengthLimit(30, LengthUnit.CHARACTERS, "VARCHAR(30)"),
)


def test_check_mask_allowed_accepts_a_literal_that_fits_the_column() -> None:
    check_mask_allowed(_SHORT_TEXT_COLUMN_INFO, LiteralMask("x" * 30))


def test_check_mask_allowed_rejects_a_fixed_length_value_longer_than_the_column_allows() -> None:
    with pytest.raises(ValueError, match="does not fit in column 'email'"):
        check_mask_allowed(_SHORT_TEXT_COLUMN_INFO, LiteralMask("x" * 31))
