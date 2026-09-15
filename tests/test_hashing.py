from __future__ import annotations

import hashlib
import hmac
from dataclasses import replace

import pytest

from doppelt.models.column_info import (
    ColumnCategory,
    ColumnInfo,
    EnforcedLengthLimit,
    LengthUnit,
    NoLengthLimit,
)
from doppelt.models.hashing import HmacKey, check_hash_allowed, is_hashed_value, read_hash_key_id
from doppelt.models.key_source import compute_key_id

_HMAC_KEY = HmacKey.build(bytes(range(32)))
_OTHER_HMAC_KEY = HmacKey.build(bytes(range(1, 33)))
_TEXT_COLUMN_INFO = ColumnInfo(
    name="email",
    category=ColumnCategory.TEXT,
    is_timezone_aware=False,
    is_generated=False,
    has_foreign_key=False,
    has_check=False,
    is_primary_key=False,
    nullable=True,
    is_unique=False,
    enum_members=None,
    length_limit=NoLengthLimit(),
)


@pytest.mark.parametrize("length", [0, 16, 31])
def test_hmac_key_must_be_at_least_32_bytes(length: int) -> None:
    with pytest.raises(ValueError, match="at least 32 bytes"):
        HmacKey.build(bytes(length))


@pytest.mark.parametrize("length", [32, 64, 100])
def test_hmac_key_accepts_32_bytes_or_more(length: int) -> None:
    assert HmacKey.build(bytes(length)).material == bytes(length)


def test_hmac_key_repr_leaves_out_the_key_material() -> None:
    assert repr(bytes(range(32))) not in repr(_HMAC_KEY)


def test_hmac_key_id_is_computed_from_the_key() -> None:
    assert _HMAC_KEY.key_id == compute_key_id(bytes(range(32)))


def test_hash_value_is_the_prefix_the_key_id_and_the_hmac_sha256_digest() -> None:
    expected_digest = hmac.new(bytes(range(32)), b"alice@example.com", hashlib.sha256).hexdigest()

    hashed_value = _HMAC_KEY.hash_value("alice@example.com")

    assert hashed_value == f"doppelt-hash:{_HMAC_KEY.key_id}:{expected_digest}"
    assert len(hashed_value) == 86


def test_hash_value_is_deterministic_and_depends_on_the_key() -> None:
    assert _HMAC_KEY.hash_value("alice@example.com") == _HMAC_KEY.hash_value("alice@example.com")
    assert _HMAC_KEY.hash_value("alice@example.com") != _OTHER_HMAC_KEY.hash_value(
        "alice@example.com"
    )


def test_hash_value_hashes_null_as_the_empty_string() -> None:
    assert _HMAC_KEY.hash_value(None) == _HMAC_KEY.hash_value("")


def test_hash_value_hashes_a_non_text_value_as_its_text() -> None:
    assert _HMAC_KEY.hash_value(42) == _HMAC_KEY.hash_value("42")


def test_is_hashed_value_tells_a_hashed_value_from_a_plain_one() -> None:
    assert is_hashed_value(_HMAC_KEY.hash_value("alice@example.com"))
    assert not is_hashed_value("alice@example.com")


def test_read_hash_key_id_returns_the_id_of_the_key_that_hashed_the_value() -> None:
    assert read_hash_key_id(_OTHER_HMAC_KEY.hash_value("x")) == _OTHER_HMAC_KEY.key_id


def test_check_hash_allowed_accepts_a_nullable_text_column() -> None:
    check_hash_allowed(_TEXT_COLUMN_INFO)


@pytest.mark.parametrize(
    "column_info",
    [
        replace(_TEXT_COLUMN_INFO, nullable=False, is_unique=True),
        replace(_TEXT_COLUMN_INFO, nullable=False, is_unique=True, is_primary_key=True),
        replace(_TEXT_COLUMN_INFO, has_foreign_key=True),
        replace(_TEXT_COLUMN_INFO, has_check=True),
        replace(
            _TEXT_COLUMN_INFO,
            length_limit=EnforcedLengthLimit(86, LengthUnit.CHARACTERS, "VARCHAR(86)"),
        ),
    ],
    ids=["not-null-unique", "primary-key", "nullable-foreign-key", "nullable-check", "fits"],
)
def test_check_hash_allowed_accepts(column_info: ColumnInfo) -> None:
    check_hash_allowed(column_info)


@pytest.mark.parametrize(
    ("column_info", "message"),
    [
        (replace(_TEXT_COLUMN_INFO, category=ColumnCategory.INTEGER), "only text columns"),
        (replace(_TEXT_COLUMN_INFO, is_generated=True), "GENERATED ALWAYS"),
        (
            replace(_TEXT_COLUMN_INFO, nullable=False, has_foreign_key=True),
            "NOT NULL with a FOREIGN KEY",
        ),
        (replace(_TEXT_COLUMN_INFO, nullable=False, has_check=True), "CHECK constraint"),
        (
            replace(
                _TEXT_COLUMN_INFO,
                length_limit=EnforcedLengthLimit(85, LengthUnit.CHARACTERS, "VARCHAR(85)"),
            ),
            "does not fit in column 'email'",
        ),
    ],
    ids=["integer", "generated", "not-null-foreign-key", "not-null-check", "too-short"],
)
def test_check_hash_allowed_rejects(column_info: ColumnInfo, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        check_hash_allowed(column_info)
