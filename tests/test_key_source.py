import base64
from pathlib import Path

import pytest

from doppelt.models.key_source import FileKeySource, KeySource, compute_key_id


def test_missing_key_file_raises_value_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="can't read key file"):
        FileKeySource(str(tmp_path / "missing.key")).load()


def test_literal_key_source_repr_leaves_out_the_key() -> None:
    encoded_key = base64.b64encode(bytes(range(32))).decode()

    key_source = KeySource.parse(f"literal:{encoded_key}")

    assert encoded_key not in repr(key_source)


@pytest.mark.parametrize("length", [16, 32, 64])
def test_key_source_loads_a_key_of_any_length(length: int) -> None:
    key_material = bytes(range(length))
    encoded_key = base64.b64encode(key_material).decode()

    assert KeySource.parse(f"literal:{encoded_key}").load() == key_material


def test_key_source_rejects_a_key_that_is_not_base64() -> None:
    with pytest.raises(ValueError, match="not valid base64"):
        KeySource.parse("literal:not base64!").load()


def test_key_id_is_eight_hex_characters_that_do_not_reveal_the_key() -> None:
    key_material = bytes(range(32))

    key_id = compute_key_id(key_material)

    assert len(key_id) == 8
    assert int(key_id, 16) >= 0
    assert key_id not in key_material.hex()


def test_key_id_is_the_same_for_the_same_key_and_differs_between_keys() -> None:
    assert compute_key_id(bytes(range(32))) == compute_key_id(bytes(range(32)))
    assert compute_key_id(bytes(range(32))) != compute_key_id(bytes(range(1, 33)))
