"""Keyed hashing of column values with HMAC-SHA256, stored in place of the original value.

Hashing replaces a value with a pseudonym: the same value always hashes to the same pseudonym
under the same key, so hashed columns can still be joined, grouped or counted. Without the key,
the pseudonym can't be traced back to the value, even for values that are easy to guess, such as
email addresses.

A hashed value is stored as `doppelt-hash:<key id>:<hex digest>`. The prefix tells a hashed value
apart from a plain one, and the key id tells a value hashed with another key apart from one hashed
with the current key.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass, field
from typing import Any

from doppelt.models.column_info import ColumnCategory, ColumnInfo
from doppelt.models.key_source import KEY_ID_BYTES, compute_key_id

# RFC 2104 advises against HMAC keys shorter than the hash's output, which is 32 bytes for
# SHA-256. A longer key is allowed but adds no strength.
_MIN_HMAC_KEY_BYTES = 32

_HASH_PREFIX = "doppelt-hash:"

# Every hashed value is as long as this one, so it tells whether hashed values fit in a column
# before any row is read.
_HASHED_VALUE_EXAMPLE = f"{_HASH_PREFIX}{'0' * KEY_ID_BYTES * 2}:{'0' * 64}"


@dataclass(frozen=True)
class HmacKey:
    """A key that hashes column values with HMAC-SHA256.

    Attributes:
        material: The key's bytes. They are left out of the repr, so that they never show up in a
            log line or an error message.
        key_id: The key's id, stored with each value it hashes.
    """

    material: bytes = field(repr=False)
    key_id: str

    @classmethod
    def build(cls, material: bytes) -> HmacKey:
        """Check that `material` is long enough to be an HMAC-SHA256 key, and build the key from
        it.

        Args:
            material: The key's bytes, as loaded from its key source.

        Raises:
            ValueError: `material` is shorter than 32 bytes.
        """
        if len(material) < _MIN_HMAC_KEY_BYTES:
            raise ValueError(
                f"HMAC key must be at least {_MIN_HMAC_KEY_BYTES} bytes, got {len(material)}"
            )
        return cls(material, compute_key_id(material))

    def hash_value(self, value: Any) -> str:
        """Hash a value, read as text. `None` is hashed as the empty string.

        Returns:
            `doppelt-hash:`, the key id, `:` and the hex digest of the value's HMAC-SHA256.
        """
        text = "" if value is None else str(value)
        digest = hmac.new(self.material, text.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{_HASH_PREFIX}{self.key_id}:{digest}"


def is_hashed_value(stored: str) -> bool:
    """Whether `stored` looks like a hashed value. It only checks the prefix, so a plain value
    that happens to start with `doppelt-hash:` is taken as hashed.

    Args:
        stored: The column's value.
    """
    return stored.startswith(_HASH_PREFIX)


def read_hash_key_id(stored: str) -> str:
    """Return the id of the key that a hashed value was hashed with.

    Args:
        stored: A value for which `is_hashed_value` holds.
    """
    key_id, _, _ = stored.removeprefix(_HASH_PREFIX).partition(":")
    return key_id


def check_hash_allowed(column_info: ColumnInfo) -> None:
    """Check that a column can be hashed, given its type and constraints.

    A hashed value is text, so only text columns can hold it. These are the same rules that
    `partial` masks follow: a NOT NULL column can't have a FOREIGN KEY or a CHECK constraint, and
    a nullable one can.

    Args:
        column_info: The column as reflected from the database.

    Raises:
        ValueError: The column can't be hashed.
    """
    name = column_info.name
    if column_info.category is not ColumnCategory.TEXT:
        raise ValueError(f"cannot hash column {name!r}: only text columns can be hashed")
    if column_info.is_generated:
        raise ValueError(f"cannot hash column {name!r}: column is GENERATED ALWAYS (read-only)")
    if not column_info.nullable and column_info.has_foreign_key:
        raise ValueError(
            f"cannot hash column {name!r}: column is NOT NULL with a FOREIGN KEY constraint"
        )
    if not column_info.nullable and column_info.has_check:
        raise ValueError(f"cannot hash column {name!r}: column is NOT NULL with a CHECK constraint")
    column_info.length_limit.check_fits(_HASHED_VALUE_EXAMPLE, name, "a hashed value")
