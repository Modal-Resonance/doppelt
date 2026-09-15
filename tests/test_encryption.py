from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from doppelt.models.column_info import (
    ColumnCategory,
    ColumnInfo,
    LengthUnit,
    NoLengthLimit,
    PaddedLengthLimit,
)
from doppelt.models.encryption import (
    BinaryFormat,
    EncryptionKey,
    TextFormat,
    check_encryption_allowed,
)
from doppelt.models.key_source import compute_key_id

_ENCRYPTION_KEY = EncryptionKey.build(bytes(range(32)))
_OTHER_ENCRYPTION_KEY = EncryptionKey.build(bytes(range(1, 33)))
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


@pytest.mark.parametrize("length", [0, 16, 31, 33, 64])
def test_encryption_key_must_be_32_bytes(length: int) -> None:
    with pytest.raises(ValueError, match="must be 32 bytes"):
        EncryptionKey.build(bytes(length))


def test_encryption_key_repr_leaves_out_the_key_material() -> None:
    key_material = bytes(range(32))

    assert repr(key_material) not in repr(EncryptionKey.build(key_material))


@pytest.mark.parametrize("plaintext", ["someone@example.com", "", "ünïcödé", None])
def test_text_format_decodes_what_it_encodes(plaintext: str | None) -> None:
    stored = TextFormat().encode(plaintext, _ENCRYPTION_KEY)

    assert TextFormat().matches(stored)
    assert TextFormat().decode(stored, _ENCRYPTION_KEY) == plaintext


@pytest.mark.parametrize("plaintext", [b"\x00\xffdata", b"", None])
def test_binary_format_decodes_what_it_encodes(plaintext: bytes | None) -> None:
    stored = BinaryFormat().encode(plaintext, _ENCRYPTION_KEY)

    assert BinaryFormat().matches(stored)
    assert BinaryFormat().decode(stored, _ENCRYPTION_KEY) == plaintext


def test_text_format_encrypts_null_and_empty_differently() -> None:
    null_stored = TextFormat().encode(None, _ENCRYPTION_KEY)
    empty_stored = TextFormat().encode("", _ENCRYPTION_KEY)

    assert TextFormat().decode(null_stored, _ENCRYPTION_KEY) is None
    assert TextFormat().decode(empty_stored, _ENCRYPTION_KEY) == ""


def test_text_format_encrypts_the_same_value_differently_each_time() -> None:
    assert TextFormat().encode("x", _ENCRYPTION_KEY) != TextFormat().encode("x", _ENCRYPTION_KEY)


def test_formats_do_not_match_plain_values() -> None:
    assert not TextFormat().matches("someone@example.com")
    assert not BinaryFormat().matches(b"\x00\xffdata")


def test_text_format_rejects_a_value_that_is_not_encrypted() -> None:
    with pytest.raises(ValueError, match="not a valid TextFormat"):
        TextFormat().decode("someone@example.com", _ENCRYPTION_KEY)


def test_binary_format_rejects_a_value_that_is_not_encrypted() -> None:
    with pytest.raises(ValueError, match="not a valid BinaryFormat"):
        BinaryFormat().decode(b"data", _ENCRYPTION_KEY)


def test_encryption_key_id_is_computed_from_the_key() -> None:
    assert _ENCRYPTION_KEY.key_id == compute_key_id(bytes(range(32)))


def test_text_format_stores_the_key_id_after_the_prefix() -> None:
    stored = TextFormat().encode("someone@example.com", _ENCRYPTION_KEY)

    assert stored.startswith(f"doppelt-encrypted:{_ENCRYPTION_KEY.key_id}:")
    assert TextFormat().read_key_id(stored) == _ENCRYPTION_KEY.key_id


def test_binary_format_stores_the_key_id_after_the_prefix() -> None:
    stored = BinaryFormat().encode(b"data", _ENCRYPTION_KEY)

    assert stored.startswith(b"doppelt-encrypted:" + bytes.fromhex(_ENCRYPTION_KEY.key_id))
    assert BinaryFormat().read_key_id(stored) == _ENCRYPTION_KEY.key_id


@pytest.mark.parametrize(
    ("storage_format", "plaintext"),
    [(TextFormat(), "someone@example.com"), (BinaryFormat(), b"data")],
)
def test_decoding_a_value_encrypted_with_another_key_names_both_keys(
    storage_format: TextFormat | BinaryFormat, plaintext: Any
) -> None:
    # Each format encodes and decodes its own type, `str` or `bytes`, and the parameters pair each
    # format with a value of that type. A type checker can't follow the pairing, so the values are
    # typed `Any`.
    stored: Any = storage_format.encode(plaintext, _ENCRYPTION_KEY)

    with pytest.raises(
        ValueError,
        match=(
            f"encrypted with key {_ENCRYPTION_KEY.key_id}, "
            f"not with the configured key {_OTHER_ENCRYPTION_KEY.key_id}"
        ),
    ):
        storage_format.decode(stored, _OTHER_ENCRYPTION_KEY)


@pytest.mark.parametrize(
    ("category", "storage_format"),
    [(ColumnCategory.TEXT, TextFormat()), (ColumnCategory.BINARY, BinaryFormat())],
)
def test_check_encryption_allowed_returns_the_column_storage_format(
    category: ColumnCategory, storage_format: TextFormat | BinaryFormat
) -> None:
    column_info = replace(_TEXT_COLUMN_INFO, category=category)

    assert check_encryption_allowed(column_info) == storage_format


@pytest.mark.parametrize(
    ("column_info", "message"),
    [
        (replace(_TEXT_COLUMN_INFO, category=ColumnCategory.JSON), "not yet implemented"),
        (replace(_TEXT_COLUMN_INFO, category=ColumnCategory.HSTORE), "not yet implemented"),
        (replace(_TEXT_COLUMN_INFO, category=ColumnCategory.INTEGER), "does not support"),
        (replace(_TEXT_COLUMN_INFO, is_generated=True), "GENERATED ALWAYS"),
        (replace(_TEXT_COLUMN_INFO, has_foreign_key=True), "FOREIGN KEY"),
        (replace(_TEXT_COLUMN_INFO, has_check=True), "CHECK"),
        (replace(_TEXT_COLUMN_INFO, is_primary_key=True), "PRIMARY KEY"),
        (
            replace(
                _TEXT_COLUMN_INFO,
                length_limit=PaddedLengthLimit(10, LengthUnit.CHARACTERS, "CHAR(10)"),
            ),
            "CHAR\\(10\\) pads every value to its full length",
        ),
    ],
)
def test_check_encryption_allowed_rejects_a_column_that_cannot_be_encrypted(
    column_info: ColumnInfo, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        check_encryption_allowed(column_info)
