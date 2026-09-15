from __future__ import annotations

import base64
import hashlib
import hmac
import os
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

# A key's id is computed by hashing this fixed text with HMAC-SHA256, using the key as the HMAC
# key. The id is stored next to encrypted and hashed fields to account for changes in the keys
# being used for encryption and hashing. For example, to detect that a field cannot be decrypted
# with the provided key, or to detect that a field was hashed already, but with a different key.
_KEY_ID_LABEL = b"doppelt-key-id"
# The id keeps the first 4 bytes of that HMAC, written as 8 hex characters.
KEY_ID_BYTES = 4


class KeySource(ABC):
    """The location of a secret key, such as the key that encrypts a column.

    The config names it with a URI, for example `env:DOPPELT_AES_KEY`, and `parse` turns that URI
    into one of the subclasses below. The config only says where to find the key, so the key
    itself never has to be written into the config file. `load` reads the key when a policy is
    executed or a table is decrypted.

    A key source accepts a key of any length. Each use of the key checks the length it needs.
    """

    @classmethod
    def parse(cls, uri: str) -> KeySource:
        """Parse a key-source URI (`env:VAR`, `file:/path`, ...) into a `KeySource`."""
        kind, sep, value = uri.partition(":")
        if not sep or kind not in KEY_SOURCES:
            allowed = ", ".join(KEY_SOURCES)
            raise ValueError(f"invalid key source {uri!r}: expected one of {allowed} as a prefix")
        return KEY_SOURCES[kind](value)

    @abstractmethod
    def load(self) -> bytes:
        """Fetch the key from its source and decode it.

        Returns:
            The key's bytes.

        Raises:
            ValueError: If the key can't be loaded or isn't valid base64.
        """


@dataclass(frozen=True)
class EnvKeySource(KeySource):
    """A key read from the `variable` environment variable."""

    variable: str

    def load(self) -> bytes:
        """Read the key from the environment variable and decode it.

        Raises:
            ValueError: If the environment variable isn't set or doesn't hold valid base64.
        """
        raw = os.environ.get(self.variable)
        if raw is None:
            raise ValueError(f"environment variable {self.variable!r} is not set")
        return decode_key(raw)


@dataclass(frozen=True)
class FileKeySource(KeySource):
    """A key read from the file at `path`."""

    path: str

    def load(self) -> bytes:
        """Read the key from the file and decode it.

        Raises:
            ValueError: If the file can't be read or doesn't hold valid base64.
        """
        try:
            raw = Path(self.path).read_text()
        except OSError as error:
            raise ValueError(f"can't read key file {self.path!r}: {error.strerror}") from error
        return decode_key(raw.strip())


@dataclass(frozen=True)
class LiteralKeySource(KeySource):
    """A key given directly as `value`.

    The key is left out of the repr, so that it never shows up in a log line or an error message
    through the config that holds it.
    """

    value: str = field(repr=False)

    def load(self) -> bytes:
        """Decode the key given in the config.

        Raises:
            ValueError: If `value` isn't valid base64.
        """
        return decode_key(self.value)


@dataclass(frozen=True)
class KmsKeySource(KeySource):
    value: str  # not yet implemented

    def load(self) -> bytes:
        raise ValueError("kms key source is not yet implemented")


@dataclass(frozen=True)
class VaultKeySource(KeySource):
    value: str  # not yet implemented

    def load(self) -> bytes:
        raise ValueError("vault key source is not yet implemented")


# Defined after the classes it refers to, since Python resolves the names when the module loads.
KEY_SOURCES: Mapping[str, Callable[[str], KeySource]] = {
    "env": EnvKeySource,
    "file": FileKeySource,
    "literal": LiteralKeySource,
    "kms": KmsKeySource,
    "vault": VaultKeySource,
}


def decode_key(raw: str) -> bytes:
    """Decode a key written in base64 into its bytes.

    Raises:
        ValueError: `raw` isn't valid base64.
    """
    try:
        return base64.b64decode(raw, validate=True)
    except Exception as error:
        raise ValueError("key is not valid base64") from error


def compute_key_id(key_material: bytes) -> str:
    """Compute a short id that tells a key apart from other keys, without revealing it.

    The id is stored next to each value written with the key, so that a value written with
    another key, for example before the key was rotated, can be recognised. Its only purpose is
    to notice a change of key. It plays no part in protecting the values, and anyone can read it.

    Args:
        key_material: The key's bytes.

    Returns:
        The id, as 8 hex characters.
    """
    digest = hmac.new(key_material, _KEY_ID_LABEL, hashlib.sha256).digest()
    return digest[:KEY_ID_BYTES].hex()
