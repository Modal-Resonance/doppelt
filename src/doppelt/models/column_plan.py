"""Column plans: what Doppelt writes to each column listed under a policy's `columns`.

A column plan combines a column's config with what the database says about the column, such as
its type. It is built once the table has been reflected, before any row is touched.

A column's new value is written to the due rows in one of two ways:

- If the new value is the same for every row, as with the `null`, `empty` and `literal` masks,
  a single UPDATE writes it to all due rows at once.
- If the new value is computed from the row's current value, as with encryption, hashing and the
  `partial` mask, each due row is read, its new value is computed, and it is written back to the
  same row, found by the policy's `primary_key`. This is a fetch-then-write. The read doesn't
  lock the row. The write does, and it first checks that the row still holds the values that were
  read, so a change made by another process in between is never overwritten.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from doppelt.models.column_info import ColumnCategory, ColumnInfo, LengthLimit
from doppelt.models.config import (
    ColumnConfig,
    EncryptColumnConfig,
    HashColumnConfig,
    MaskColumnConfig,
)
from doppelt.models.encryption import (
    EncryptionKey,
    EncryptionStorageFormat,
    check_encryption_allowed,
)
from doppelt.models.hashing import HmacKey, check_hash_allowed, is_hashed_value, read_hash_key_id
from doppelt.models.mask import (
    EmptyMask,
    LiteralMask,
    NullMask,
    PartialMask,
    check_mask_allowed,
)


@dataclass(frozen=True)
class Unchanged:
    """The column already holds its final value and is left as it is."""


@dataclass(frozen=True)
class NewValue:
    """The value to write to the column.

    Attributes:
        value: The new value, which can be `None` to write NULL.
    """

    value: Any


# What a column plan computes for one row's column.
ColumnUpdate = NewValue | Unchanged


@dataclass(frozen=True)
class EncryptColumnPlan:
    """A plan to encrypt a column.

    Attributes:
        name: The column's name.
        column_config: The column's `strategy: encrypt` config.
        storage_format: How the encrypted value is stored in the column, which depends on the
            column's type.
        length_limit: The maximum length of the column's values. An encrypted value is longer
            than the original one, so it may not fit even when the original did.
        encryption_key: The key to encrypt with.
    """

    name: str
    column_config: EncryptColumnConfig
    storage_format: EncryptionStorageFormat
    length_limit: LengthLimit
    encryption_key: EncryptionKey

    @classmethod
    def build(
        cls, name: str, column_config: EncryptColumnConfig, column_info: ColumnInfo
    ) -> EncryptColumnPlan:
        """Check that the column can hold encrypted values, load the encryption key, and build
        the column's plan.

        Args:
            name: The column's name.
            column_config: The column's `strategy: encrypt` config.
            column_info: The column as reflected from the database.

        Raises:
            ValueError: The column's type can't hold encrypted values, or the encryption key
                can't be loaded or isn't 32 bytes long.
        """
        return cls(
            name,
            column_config,
            check_encryption_allowed(column_info),
            column_info.length_limit,
            EncryptionKey.build(column_config.encryption_key.load()),
        )

    @property
    def requires_fetch_then_write(self) -> bool:
        """Whether each due row has to be read before it is written. This is always the case for
        encryption, because the new value is computed from the current one."""
        return self.column_config.requires_primary_key

    def find_other_key_id(self, current_value: Any) -> str | None:
        """Return the id of the key that the column's value was encrypted with, if that isn't
        this plan's key.

        Args:
            current_value: The column's value in the row.

        Returns:
            The other key's id, or `None` if the value isn't encrypted or was encrypted with this
            plan's key.
        """
        if current_value is None or not self.storage_format.matches(current_value):
            return None
        key_id = self.storage_format.read_key_id(current_value)
        return None if key_id == self.encryption_key.key_id else key_id

    def compute_update(self, current_value: Any) -> ColumnUpdate:
        """Encrypt the column's current value.

        Args:
            current_value: The column's value in the row.

        Returns:
            The encrypted value, or `Unchanged` if the value is already encrypted, so that
            running a policy again doesn't encrypt a value twice. A value encrypted with another
            key is left unchanged too, because it can't be decrypted to encrypt it again.

        Raises:
            ValueError: The encrypted value is longer than the column allows. The database would
                reject it, or truncate it so that it could never be decrypted.
        """
        if current_value is not None and self.storage_format.matches(current_value):
            return Unchanged()
        encrypted_value = self.storage_format.encode(current_value, self.encryption_key)
        self.length_limit.check_fits(encrypted_value, self.name, "an encrypted value")
        return NewValue(encrypted_value)


@dataclass(frozen=True)
class HashColumnPlan:
    """A plan to hash a column.

    Attributes:
        name: The column's name.
        column_config: The column's `strategy: hash` config.
        length_limit: The maximum length of the column's values.
        hmac_key: The key to hash with.
    """

    name: str
    column_config: HashColumnConfig
    length_limit: LengthLimit
    hmac_key: HmacKey

    @classmethod
    def build(
        cls, name: str, column_config: HashColumnConfig, column_info: ColumnInfo
    ) -> HashColumnPlan:
        """Check that the column can hold hashed values, load the HMAC key, and build the
        column's plan.

        Args:
            name: The column's name.
            column_config: The column's `strategy: hash` config.
            column_info: The column as reflected from the database.

        Raises:
            ValueError: The column can't hold hashed values, or the HMAC key can't be loaded or
                is shorter than 32 bytes.
        """
        check_hash_allowed(column_info)
        return cls(
            name,
            column_config,
            column_info.length_limit,
            HmacKey.build(column_config.hmac_key.load()),
        )

    @property
    def requires_fetch_then_write(self) -> bool:
        """Whether each due row has to be read before it is written. This is always the case for
        hashing, because the new value is computed from the current one."""
        return self.column_config.requires_primary_key

    def find_other_key_id(self, current_value: Any) -> str | None:
        """Return the id of the key that the column's value was hashed with, if that isn't this
        plan's key.

        Args:
            current_value: The column's value in the row.

        Returns:
            The other key's id, or `None` if the value isn't hashed or was hashed with this
            plan's key.
        """
        if not isinstance(current_value, str) or not is_hashed_value(current_value):
            return None
        key_id = read_hash_key_id(current_value)
        return None if key_id == self.hmac_key.key_id else key_id

    def compute_update(self, current_value: Any) -> ColumnUpdate:
        """Hash the column's current value.

        Args:
            current_value: The column's value in the row.

        Returns:
            The hashed value, or `Unchanged` if the value is already hashed, so that running a
            policy again doesn't hash a hash. A value hashed with another key is left unchanged
            too, because its original value is gone.
        """
        if isinstance(current_value, str) and is_hashed_value(current_value):
            return Unchanged()
        return NewValue(self.hmac_key.hash_value(current_value))


@dataclass(frozen=True)
class MaskColumnPlan:
    """A plan to mask a column.

    Attributes:
        name: The column's name.
        column_config: The column's `strategy: mask` config.
        category: The column's type category. The `empty` mask uses it to write an empty value
            of the column's type.
        length_limit: The maximum length of the column's values.
    """

    name: str
    column_config: MaskColumnConfig
    category: ColumnCategory
    length_limit: LengthLimit

    @property
    def requires_fetch_then_write(self) -> bool:
        """Whether each due row has to be read before it is written. This is the case for the
        `partial` mask, which computes the new value from the current one."""
        return self.column_config.requires_primary_key

    def compute_update(self, current_value: Any) -> NewValue:
        """Mask the column's current value.

        A masked value can't be told apart from an unmasked one, so the value is masked again
        each time the policy runs. Every mask then writes the same value again.

        Args:
            current_value: The column's value in the row. Only the `partial` mask reads it.

        Returns:
            The masked value.

        Raises:
            ValueError: The masked value is longer than the column allows. This can happen with
                the `partial` mask, when its replacement character takes more bytes than the
                characters it replaces.
        """
        mask = self.column_config.mask
        match mask:
            case EmptyMask():
                masked_value = mask.compute(self.category)
            case PartialMask():
                masked_value = mask.compute(current_value)
            case NullMask() | LiteralMask():
                masked_value = mask.compute()
            case _:
                # `MaskStrategy` is a base class, not a union, so nothing checks that the cases
                # above cover every mask. A mask added without a case here fails at this line,
                # instead of leaving `masked_value` unset.
                raise AssertionError(f"no case for mask {mask!r}")
        if isinstance(masked_value, str):
            self.length_limit.check_fits(masked_value, self.name, "a masked value")
        return NewValue(masked_value)


# A plan for one of the columns listed under a policy's `columns`.
ColumnPlan = EncryptColumnPlan | HashColumnPlan | MaskColumnPlan


def build_column_plan(
    name: str, column_config: ColumnConfig, table: str, column_info: ColumnInfo | None
) -> ColumnPlan:
    """Check a column's config against the column as the database describes it, and build the
    column's plan. For an encrypted or hashed column, this also loads its key.

    Args:
        name: The column's name.
        column_config: The column's `strategy: encrypt`, `strategy: hash` or `strategy: mask`
            config.
        table: The table the column belongs to, for the error message.
        column_info: The column as reflected from the database, or `None` if the table has no
            such column.

    Returns:
        The column's plan.

    Raises:
        ValueError: The column doesn't exist, its config doesn't suit the column's type, or its
            key can't be loaded.
    """
    if column_info is None:
        raise ValueError(f"column {name!r} does not exist on table {table!r}")
    match column_config:
        case EncryptColumnConfig():
            return EncryptColumnPlan.build(name, column_config, column_info)
        case HashColumnConfig():
            return HashColumnPlan.build(name, column_config, column_info)
        case MaskColumnConfig():
            check_mask_allowed(column_info, column_config.mask)
            return MaskColumnPlan(
                name, column_config, column_info.category, column_info.length_limit
            )
        case _:
            # `ColumnConfig` is a base class, not a union, so nothing checks that the cases above
            # cover every column config. One added without a case here fails at this line.
            raise AssertionError(f"no case for column config {column_config!r}")


def build_column_plans(
    column_configs: Mapping[str, ColumnConfig], table: str, column_infos: list[ColumnInfo]
) -> list[ColumnPlan]:
    """Build the plan of each configured column, in the order the columns were declared.

    Args:
        column_configs: The configs of the columns to plan, by column name.
        table: The table the columns belong to, for error messages.
        column_infos: The table's columns, as reflected from the database.

    Returns:
        The plans, one per entry of `column_configs`.

    Raises:
        ValueError: A column doesn't exist, its config doesn't suit the column's type, or its key
            can't be loaded.
    """
    schema_by_name = {info.name: info for info in column_infos}
    return [
        build_column_plan(name, column_config, table, schema_by_name.get(name))
        for name, column_config in column_configs.items()
    ]


def compute_column_updates(
    plans: list[ColumnPlan], current_values: Mapping[str, Any]
) -> dict[str, Any]:
    """Compute the new values that `plans` write to one row.

    Args:
        plans: The plans of the columns to write.
        current_values: The row's current value of each column, by column name.

    Returns:
        The new value of each column that changes, by column name. Columns left `Unchanged` are
        not included.
    """
    column_updates = [(plan.name, plan.compute_update(current_values[plan.name])) for plan in plans]
    return {
        name: column_update.value
        for name, column_update in column_updates
        if isinstance(column_update, NewValue)
    }
