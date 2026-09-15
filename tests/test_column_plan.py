from __future__ import annotations

import base64
from dataclasses import replace

import pytest

from doppelt.models.column_info import (
    ColumnCategory,
    ColumnInfo,
    EnforcedLengthLimit,
    LengthUnit,
    NoLengthLimit,
    UnenforcedLengthLimit,
)
from doppelt.models.column_plan import (
    EncryptColumnPlan,
    HashColumnPlan,
    MaskColumnPlan,
    NewValue,
    Unchanged,
    build_column_plan,
)
from doppelt.models.config import EncryptColumnConfig, HashColumnConfig, MaskColumnConfig
from doppelt.models.encryption import EncryptionKey, TextFormat
from doppelt.models.hashing import HmacKey
from doppelt.models.key_source import KeySource
from doppelt.models.mask import MaskStrategy, PartialMask

_ENCRYPTION_KEY = bytes(range(32))
_ENCODED_ENCRYPTION_KEY = base64.b64encode(_ENCRYPTION_KEY).decode()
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


def test_encrypt_column_plan_repr_leaves_out_the_encryption_key() -> None:
    column_config = EncryptColumnConfig(
        strategy="encrypt", encryption_key=KeySource.parse(f"literal:{_ENCODED_ENCRYPTION_KEY}")
    )

    plan = build_column_plan("email", column_config, "users", _TEXT_COLUMN_INFO)
    assert isinstance(plan, EncryptColumnPlan)

    assert plan.encryption_key.material == _ENCRYPTION_KEY
    assert repr(_ENCRYPTION_KEY) not in repr(plan)


def test_encrypt_column_plan_finds_the_key_id_of_a_value_encrypted_with_another_key() -> None:
    plan = build_column_plan("email", _ENCRYPT_COLUMN_CONFIG, "users", _TEXT_COLUMN_INFO)
    assert isinstance(plan, EncryptColumnPlan)
    other_key = EncryptionKey.build(bytes(range(1, 33)))
    value_encrypted_with_other_key = TextFormat().encode("someone@example.com", other_key)
    value_encrypted_with_own_key = TextFormat().encode("someone@example.com", plan.encryption_key)

    assert plan.find_other_key_id(value_encrypted_with_other_key) == other_key.key_id
    assert plan.find_other_key_id(value_encrypted_with_own_key) is None
    assert plan.find_other_key_id("someone@example.com") is None
    assert plan.find_other_key_id(None) is None


def test_encrypt_column_plan_leaves_a_value_encrypted_with_another_key_unchanged() -> None:
    plan = build_column_plan("email", _ENCRYPT_COLUMN_CONFIG, "users", _TEXT_COLUMN_INFO)
    other_key = EncryptionKey.build(bytes(range(1, 33)))
    value_encrypted_with_other_key = TextFormat().encode("someone@example.com", other_key)

    assert plan.compute_update(value_encrypted_with_other_key) == Unchanged()


def test_encrypt_column_plan_rejects_a_key_that_is_not_32_bytes() -> None:
    encoded_short_key = base64.b64encode(bytes(16)).decode()
    column_config = EncryptColumnConfig(
        strategy="encrypt", encryption_key=KeySource.parse(f"literal:{encoded_short_key}")
    )

    with pytest.raises(ValueError, match="must be 32 bytes"):
        build_column_plan("email", column_config, "users", _TEXT_COLUMN_INFO)


def test_mask_column_plan_rejects_a_mask_it_does_not_know() -> None:
    class UnknownMask(MaskStrategy):
        pass

    column_config = MaskColumnConfig(strategy="mask", mask=UnknownMask())
    plan = MaskColumnPlan("email", column_config, ColumnCategory.TEXT, NoLengthLimit())

    with pytest.raises(AssertionError):
        plan.compute_update("someone@example.com")


_ENCRYPT_COLUMN_CONFIG = EncryptColumnConfig(
    strategy="encrypt", encryption_key=KeySource.parse(f"literal:{_ENCODED_ENCRYPTION_KEY}")
)


# "someone@example.com" encrypts to about 80 characters.
@pytest.mark.parametrize(
    "length_limit",
    [
        NoLengthLimit(),
        EnforcedLengthLimit(100, LengthUnit.CHARACTERS, "VARCHAR(100)"),
        UnenforcedLengthLimit(30, "VARCHAR(30)"),
    ],
)
def test_encrypt_column_plan_writes_an_encrypted_value_the_column_accepts(
    length_limit: NoLengthLimit | EnforcedLengthLimit | UnenforcedLengthLimit,
) -> None:
    column_info = replace(_TEXT_COLUMN_INFO, length_limit=length_limit)
    plan = build_column_plan("email", _ENCRYPT_COLUMN_CONFIG, "users", column_info)

    assert isinstance(plan.compute_update("someone@example.com"), NewValue)


def test_encrypt_column_plan_rejects_an_encrypted_value_longer_than_the_column_allows() -> None:
    column_info = replace(
        _TEXT_COLUMN_INFO,
        length_limit=EnforcedLengthLimit(30, LengthUnit.CHARACTERS, "VARCHAR(30)"),
    )
    plan = build_column_plan("email", _ENCRYPT_COLUMN_CONFIG, "users", column_info)

    with pytest.raises(ValueError, match="does not fit in column 'email'"):
        plan.compute_update("someone@example.com")


def test_mask_column_plan_rejects_a_masked_value_longer_in_bytes_than_the_column_allows() -> None:
    # Each "é" takes two bytes in UTF-8, so the masked value is 10 characters but 20 bytes long.
    column_config = MaskColumnConfig(
        strategy="mask", mask=PartialMask(keep_first=0, keep_last=0, replacement_char="é")
    )
    plan = MaskColumnPlan(
        "email",
        column_config,
        ColumnCategory.TEXT,
        EnforcedLengthLimit(10, LengthUnit.BYTES, "TINYTEXT"),
    )

    with pytest.raises(ValueError, match="a masked value of 20 bytes does not fit"):
        plan.compute_update("a" * 10)


_HASH_COLUMN_CONFIG = HashColumnConfig(
    strategy="hash",
    hmac_key=KeySource.parse(f"literal:{base64.b64encode(bytes(range(32))).decode()}"),
)


def test_hash_column_plan_hashes_the_current_value() -> None:
    plan = build_column_plan("email", _HASH_COLUMN_CONFIG, "users", _TEXT_COLUMN_INFO)

    assert plan.compute_update("someone@example.com") == NewValue(
        HmacKey.build(bytes(range(32))).hash_value("someone@example.com")
    )


def test_hash_column_plan_leaves_a_hashed_value_unchanged() -> None:
    plan = build_column_plan("email", _HASH_COLUMN_CONFIG, "users", _TEXT_COLUMN_INFO)
    assert isinstance(plan, HashColumnPlan)
    hashed_update = plan.compute_update("someone@example.com")
    assert isinstance(hashed_update, NewValue)

    assert plan.compute_update(hashed_update.value) == Unchanged()
    assert plan.find_other_key_id(hashed_update.value) is None


def test_hash_column_plan_leaves_a_value_hashed_with_another_key_unchanged() -> None:
    plan = build_column_plan("email", _HASH_COLUMN_CONFIG, "users", _TEXT_COLUMN_INFO)
    assert isinstance(plan, HashColumnPlan)
    other_key = HmacKey.build(bytes(range(1, 33)))
    value_hashed_with_other_key = other_key.hash_value("someone@example.com")

    assert plan.compute_update(value_hashed_with_other_key) == Unchanged()
    assert plan.find_other_key_id(value_hashed_with_other_key) == other_key.key_id
    assert plan.find_other_key_id("someone@example.com") is None
    assert plan.find_other_key_id(None) is None


def test_hash_column_plan_rejects_a_key_shorter_than_32_bytes() -> None:
    column_config = HashColumnConfig(
        strategy="hash", hmac_key=KeySource.parse(f"literal:{base64.b64encode(bytes(16)).decode()}")
    )

    with pytest.raises(ValueError, match="at least 32 bytes"):
        build_column_plan("email", column_config, "users", _TEXT_COLUMN_INFO)


def test_hash_column_plan_rejects_a_non_text_column() -> None:
    column_info = replace(_TEXT_COLUMN_INFO, category=ColumnCategory.INTEGER)

    with pytest.raises(ValueError, match="only text columns"):
        build_column_plan("age", _HASH_COLUMN_CONFIG, "users", column_info)
