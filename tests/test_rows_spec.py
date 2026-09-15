import pytest

from doppelt.services.policy_service import RowsSpec


def test_rows_n_sets_limit_with_offset_0() -> None:
    assert RowsSpec.parse("20") == RowsSpec(limit=20, offset=0)


def test_rows_offset_comma_n_sets_both() -> None:
    assert RowsSpec.parse("50,10") == RowsSpec(limit=10, offset=50)


def test_rows_zero_limit_is_valid() -> None:
    assert RowsSpec.parse("0") == RowsSpec(limit=0, offset=0)


@pytest.mark.parametrize("raw", ["-1", "-1,5", "5,-1", "abc", "1,2,3", ""])
def test_rejects_malformed_or_negative_specs(raw: str) -> None:
    with pytest.raises(ValueError):
        RowsSpec.parse(raw)
