from __future__ import annotations

import sqlalchemy as sa

from doppelt.infra.table_repository import TableRepository
from doppelt.models.column_info import ColumnInfo
from doppelt.models.mask import (
    EmptyMask,
    LiteralMask,
    NullMask,
    PartialMask,
    check_mask_allowed,
)


def _engine() -> sa.Engine:
    return sa.create_engine("sqlite:///:memory:")


def _column_info(engine: sa.Engine, table_name: str, column_name: str) -> ColumnInfo:
    columns = TableRepository(engine, table_name).reflect_columns()
    return next(info for info in columns if info.name == column_name)


def test_nullable_text_column_allows_any_strategy() -> None:
    engine = _engine()
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE t (id INTEGER, notes TEXT)")
    info = _column_info(engine, "t", "notes")
    for strategy in [NullMask(), EmptyMask(), LiteralMask("x"), PartialMask(0, 4, "*")]:
        check_mask_allowed(info, strategy)  # must not raise


def test_not_null_text_column_rejects_null_strategy() -> None:
    engine = _engine()
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE t (id INTEGER, notes TEXT NOT NULL)")
    info = _column_info(engine, "t", "notes")
    try:
        check_mask_allowed(info, NullMask())
        raise AssertionError("expected ValueError")
    except ValueError as error:
        assert "NOT NULL" in str(error)


def test_not_null_text_column_allows_empty_literal_partial() -> None:
    engine = _engine()
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE t (id INTEGER, notes TEXT NOT NULL)")
    info = _column_info(engine, "t", "notes")
    for strategy in [EmptyMask(), LiteralMask("x"), PartialMask(0, 4, "*")]:
        check_mask_allowed(info, strategy)  # must not raise


def test_partial_rejected_on_non_text_column() -> None:
    engine = _engine()
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE t (id INTEGER, age INTEGER)")
    info = _column_info(engine, "t", "age")
    try:
        check_mask_allowed(info, PartialMask(0, 4, "*"))
        raise AssertionError("expected ValueError")
    except ValueError as error:
        assert "only valid for text columns" in str(error)


def test_not_null_integer_column_allows_empty_and_literal() -> None:
    engine = _engine()
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE t (id INTEGER, age INTEGER NOT NULL)")
    info = _column_info(engine, "t", "age")
    check_mask_allowed(info, EmptyMask())
    check_mask_allowed(info, LiteralMask("0"))


def test_not_null_boolean_column_allows_empty_and_literal_only() -> None:
    engine = _engine()
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE t (id INTEGER, active BOOLEAN NOT NULL)")
    info = _column_info(engine, "t", "active")
    check_mask_allowed(info, EmptyMask())
    check_mask_allowed(info, LiteralMask("0"))
    # partial is rejected for being non-text (checked ahead of the boolean-specific rule)
    try:
        check_mask_allowed(info, PartialMask(0, 4, "*"))
        raise AssertionError("expected ValueError")
    except ValueError as error:
        assert "text columns" in str(error)
    # null is rejected by the boolean-specific rule itself (it's not text-only, so it reaches it)
    try:
        check_mask_allowed(info, NullMask())
        raise AssertionError("expected ValueError")
    except ValueError as error:
        assert "boolean" in str(error).lower()


def test_generated_column_is_always_a_hard_error() -> None:
    engine = _engine()
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE t (id INTEGER, price INTEGER, doubled INTEGER GENERATED ALWAYS AS (price * 2))"
        )
    info = _column_info(engine, "t", "doubled")
    try:
        check_mask_allowed(info, LiteralMask("0"))
        raise AssertionError("expected ValueError")
    except ValueError as error:
        assert "GENERATED ALWAYS" in str(error)


def test_check_constraint_column_only_allows_literal() -> None:
    engine = _engine()
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE t (id INTEGER, notes TEXT NOT NULL CHECK (length(notes) > 0))"
        )
    info = _column_info(engine, "t", "notes")
    check_mask_allowed(info, LiteralMask("x"))
    try:
        check_mask_allowed(info, EmptyMask())
        raise AssertionError("expected ValueError")
    except ValueError as error:
        assert "CHECK constraint" in str(error)


def test_not_null_unique_column_rejects_empty() -> None:
    engine = _engine()
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE t (id INTEGER, email TEXT NOT NULL UNIQUE)")
    info = _column_info(engine, "t", "email")
    check_mask_allowed(info, LiteralMask("x"))
    check_mask_allowed(info, PartialMask(0, 4, "*"))
    try:
        check_mask_allowed(info, EmptyMask())
        raise AssertionError("expected ValueError")
    except ValueError as error:
        assert "UNIQUE" in str(error)


def test_unsupported_column_type_is_a_hard_error() -> None:
    engine = _engine()
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE t (id INTEGER, payload BLOB)")
    info = _column_info(engine, "t", "payload")
    try:
        check_mask_allowed(info, LiteralMask("x"))
        raise AssertionError("expected ValueError")
    except ValueError as error:
        assert "does not support masking" in str(error)
