"""Encryption of column values with AES-256-GCM, stored in place of the original value.

An encrypted value is wrapped in an envelope whose shape depends on the column's type, so that
the database still accepts it as a value of that type. The envelope starts with a known prefix,
which tells an encrypted value apart from a plain one, followed by the id of the key the value was
encrypted with, which tells a value encrypted with another key apart from one encrypted with the
current key.
"""

from __future__ import annotations

import base64
import os
from dataclasses import dataclass, field

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from doppelt.models.column_info import ColumnCategory, ColumnInfo, PaddedLengthLimit
from doppelt.models.key_source import KEY_ID_BYTES, compute_key_id

_NONCE_BYTES = 12
_ENCRYPTION_KEY_BYTES = 32
_NULL_MARKER = b"\x00"
_VALUE_MARKER = b"\x01"

_TEXT_PREFIX = "doppelt-encrypted:"
_BINARY_PREFIX = b"doppelt-encrypted:"

# JSON and HSTORE values are converted to Python dicts and lists by the database driver, which
# the text envelope can't hold.
_NOT_YET_IMPLEMENTED_CATEGORIES = frozenset({ColumnCategory.JSON, ColumnCategory.HSTORE})


def check_encryption_allowed(column_info: ColumnInfo) -> EncryptionStorageFormat:
    """Check that a column can be encrypted, given its type and constraints.

    Args:
        column_info: The column as reflected from the database.

    Returns:
        The format the column's encrypted values are stored in.

    Raises:
        ValueError: The column can't be encrypted.
    """
    name = column_info.name
    if column_info.category in _NOT_YET_IMPLEMENTED_CATEGORIES:
        raise ValueError(
            f"column {name!r}: {column_info.category} column encryption is not yet implemented"
        )
    # `variable_length_type` is the type suggested instead of one that pads its values.
    match column_info.category:
        case ColumnCategory.TEXT:
            storage_format: EncryptionStorageFormat = TextFormat()
            variable_length_type = "VARCHAR"
        case ColumnCategory.BINARY:
            storage_format = BinaryFormat()
            variable_length_type = "VARBINARY"
        case _:
            raise ValueError(
                f"cannot encrypt column {name!r}: type does not support in-place encryption"
            )
    match column_info.length_limit:
        case PaddedLengthLimit(column_type=column_type):
            # A padded value is as long as the column, and its encrypted value is longer.
            raise ValueError(
                f"cannot encrypt column {name!r}: {column_type} pads every value to its full "
                f"length, so an encrypted value never fits. Use {variable_length_type} instead."
            )
        case _:
            pass
    if column_info.is_generated:
        raise ValueError(f"cannot encrypt column {name!r}: column is GENERATED ALWAYS (read-only)")
    if column_info.has_foreign_key:
        raise ValueError(f"cannot encrypt column {name!r}: column has a FOREIGN KEY constraint")
    if column_info.has_check:
        raise ValueError(f"cannot encrypt column {name!r}: column has a CHECK constraint")
    if column_info.is_primary_key:
        raise ValueError(f"cannot encrypt column {name!r}: column is a PRIMARY KEY")
    return storage_format


@dataclass(frozen=True)
class EncryptionKey:
    """An AES-256 key, which encrypts and decrypts column values.

    Attributes:
        material: The key's 32 bytes. They are left out of the repr, so that they never show up
            in a log line or an error message.
        key_id: The key's id, stored with each value it encrypts.
    """

    material: bytes = field(repr=False)
    key_id: str

    @classmethod
    def build(cls, material: bytes) -> EncryptionKey:
        """Check that `material` can be an AES-256 key, and build the key from it.

        Args:
            material: The key's bytes, as loaded from its key source.

        Raises:
            ValueError: `material` isn't 32 bytes long.
        """
        if len(material) != _ENCRYPTION_KEY_BYTES:
            raise ValueError(
                f"encryption key must be {_ENCRYPTION_KEY_BYTES} bytes for AES-256, "
                f"got {len(material)}"
            )
        return cls(material, compute_key_id(material))


@dataclass(frozen=True)
class TextFormat:
    """The format of an encrypted TEXT, VARCHAR, CHAR or CLOB column.

    The value is stored as `doppelt-encrypted:<key id>:<base64>`.
    """

    def matches(self, stored: str) -> bool:
        """Whether `stored` looks like an encrypted value. It only checks the prefix, so a plain
        value that happens to start with it is taken as encrypted.

        Args:
            stored: The column's value.
        """
        return stored.startswith(_TEXT_PREFIX)

    def read_key_id(self, stored: str) -> str:
        """Return the id of the key that an encrypted value was encrypted with.

        Args:
            stored: A value that `matches` this format.
        """
        key_id, _, _ = stored.removeprefix(_TEXT_PREFIX).partition(":")
        return key_id

    def encode(self, plaintext: str | None, encryption_key: EncryptionKey) -> str:
        """Encrypt a value and wrap it in this format's envelope.

        Args:
            plaintext: The value to encrypt, or `None` to encrypt NULL.
            encryption_key: The key to encrypt with.

        Returns:
            The encrypted value.
        """
        return (
            f"{_TEXT_PREFIX}{encryption_key.key_id}:"
            f"{encrypt_text(plaintext, encryption_key.material)}"
        )

    def decode(self, stored: str, encryption_key: EncryptionKey) -> str | None:
        """Decrypt a value written by `encode`.

        Args:
            stored: The encrypted value.
            encryption_key: The key it was encrypted with.

        Returns:
            The original value, or `None` if it was NULL.

        Raises:
            ValueError: `stored` isn't an encrypted value, or it was encrypted with another key.
            cryptography.exceptions.InvalidTag: The value was altered.
        """
        if not self.matches(stored):
            raise ValueError(f"not a valid TextFormat encrypted value: {stored!r}")
        _check_key_id(self.read_key_id(stored), encryption_key)
        _, _, encoded_ciphertext = stored.removeprefix(_TEXT_PREFIX).partition(":")
        return decrypt_text(encoded_ciphertext, encryption_key.material)


@dataclass(frozen=True)
class BinaryFormat:
    """The format of an encrypted BYTEA or BLOB column.

    The column's raw bytes are encrypted directly, and stored as the bytes of
    `doppelt-encrypted:` followed by the 4 bytes of the key id, the nonce, the ciphertext and the
    GCM authentication tag.
    """

    def matches(self, stored: bytes) -> bool:
        """Whether `stored` looks like an encrypted value. It only checks the prefix, so a plain
        value that happens to start with it is taken as encrypted.

        Args:
            stored: The column's value.
        """
        return stored.startswith(_BINARY_PREFIX)

    def read_key_id(self, stored: bytes) -> str:
        """Return the id of the key that an encrypted value was encrypted with, as hex
        characters.

        Args:
            stored: A value that `matches` this format.
        """
        return stored[len(_BINARY_PREFIX) : len(_BINARY_PREFIX) + KEY_ID_BYTES].hex()

    def encode(self, plaintext: bytes | None, encryption_key: EncryptionKey) -> bytes:
        """Encrypt a value and wrap it in this format's envelope.

        Args:
            plaintext: The value to encrypt, or `None` to encrypt NULL.
            encryption_key: The key to encrypt with.

        Returns:
            The encrypted value.
        """
        return (
            _BINARY_PREFIX
            + bytes.fromhex(encryption_key.key_id)
            + encrypt_bytes(plaintext, encryption_key.material)
        )

    def decode(self, stored: bytes, encryption_key: EncryptionKey) -> bytes | None:
        """Decrypt a value written by `encode`.

        Args:
            stored: The encrypted value.
            encryption_key: The key it was encrypted with.

        Returns:
            The original value, or `None` if it was NULL.

        Raises:
            ValueError: `stored` isn't an encrypted value, or it was encrypted with another key.
            cryptography.exceptions.InvalidTag: The value was altered.
        """
        if not self.matches(stored):
            raise ValueError(f"not a valid BinaryFormat encrypted value: {stored!r}")
        _check_key_id(self.read_key_id(stored), encryption_key)
        ciphertext = stored[len(_BINARY_PREFIX) + KEY_ID_BYTES :]
        return decrypt_bytes(ciphertext, encryption_key.material)


# How a column's encrypted values are stored, which depends on the column's type.
EncryptionStorageFormat = TextFormat | BinaryFormat


def _check_key_id(stored_key_id: str, encryption_key: EncryptionKey) -> None:
    """Check that a value was encrypted with `encryption_key`, given the key id stored with it.

    Raises:
        ValueError: The value was encrypted with another key.
    """
    if stored_key_id != encryption_key.key_id:
        raise ValueError(
            f"value was encrypted with key {stored_key_id}, "
            f"not with the configured key {encryption_key.key_id}"
        )


def encrypt_bytes(plaintext: bytes | None, encryption_key: bytes) -> bytes:
    """Encrypt a value with AES-256-GCM.

    NULL is encrypted too, instead of being left as NULL, so that the encrypted column doesn't
    reveal which rows held NULL. A marker byte in front of the plaintext tells NULL apart from an
    empty value, and is encrypted with it.

    Args:
        plaintext: The value to encrypt, or `None` to encrypt NULL.
        encryption_key: The 32-byte AES-256 key.

    Returns:
        The 12-byte random nonce, followed by the ciphertext and the 16-byte GCM authentication
        tag.
    """
    nonce = os.urandom(_NONCE_BYTES)
    marker = _NULL_MARKER if plaintext is None else _VALUE_MARKER
    payload = marker + (plaintext or b"")
    return nonce + AESGCM(encryption_key).encrypt(nonce, payload, None)


def decrypt_bytes(ciphertext: bytes, encryption_key: bytes) -> bytes | None:
    """Decrypt a value encrypted by `encrypt_bytes`.

    Args:
        ciphertext: The encrypted value, including its nonce and authentication tag.
        encryption_key: The 32-byte AES-256 key it was encrypted with.

    Returns:
        The original value, or `None` if it was NULL.

    Raises:
        cryptography.exceptions.InvalidTag: The key is wrong or the value was altered.
    """
    nonce, sealed = ciphertext[:_NONCE_BYTES], ciphertext[_NONCE_BYTES:]
    payload = AESGCM(encryption_key).decrypt(nonce, sealed, None)
    marker, value = payload[:1], payload[1:]
    return None if marker == _NULL_MARKER else value


def encrypt_text(plaintext: str | None, encryption_key: bytes) -> str:
    """Encrypt a text value with AES-256-GCM, as `encrypt_bytes` does with its UTF-8 bytes.

    Args:
        plaintext: The value to encrypt, or `None` to encrypt NULL.
        encryption_key: The 32-byte AES-256 key.

    Returns:
        The encrypted value in base64, so that it can be stored in a text column.
    """
    payload = None if plaintext is None else plaintext.encode("utf-8")
    return base64.b64encode(encrypt_bytes(payload, encryption_key)).decode("ascii")


def decrypt_text(encoded_ciphertext: str, encryption_key: bytes) -> str | None:
    """Decrypt a value encrypted by `encrypt_text`.

    Args:
        encoded_ciphertext: The encrypted value in base64.
        encryption_key: The 32-byte AES-256 key it was encrypted with.

    Returns:
        The original value, or `None` if it was NULL.

    Raises:
        cryptography.exceptions.InvalidTag: The key is wrong or the value was altered.
    """
    plaintext = decrypt_bytes(base64.b64decode(encoded_ciphertext), encryption_key)
    return None if plaintext is None else plaintext.decode("utf-8")
