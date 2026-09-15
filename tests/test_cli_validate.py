from pathlib import Path

from tests.conftest import invoke


def _write(tmp_path: Path, contents: str) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(contents)
    return path


def test_validate_exits_zero_for_a_valid_config(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_events
            connection:
              url: "sqlite:///:memory:"
            retention: "90 days after created_at"
            delete_row: true
        """,
    )
    result = invoke(["validate", "--config", str(path)])
    assert result.exit_code == 0


def test_validate_exits_one_for_an_invalid_config(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_events
            connection:
              url: "sqlite:///:memory:"
            retention: "not a valid retention string"
            delete_row: true
        """,
    )
    result = invoke(["validate", "--config", str(path)])
    assert result.exit_code == 1


def test_validate_exits_one_for_a_missing_config_file(tmp_path: Path) -> None:
    result = invoke(["validate", "--config", str(tmp_path / "missing.yaml")])
    assert result.exit_code != 0


def test_validate_echoes_configured_mask_strategies(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_profiles
            connection:
              url: "sqlite:///:memory:"
            retention: "180 days after updated_at"
            primary_key: id
            columns:
              email:
                strategy: hash
                hmac_key: "env:DOPPELT_HMAC_KEY"
              notes:
                strategy: mask
                mask: null
        """,
    )
    result = invoke(["validate", "--config", str(path)])
    assert result.exit_code == 0
    assert "user_profiles:" in result.output
    assert "email -> strategy: hash" in result.output
    assert "notes -> mask: null" in result.output


def test_validate_echoes_encrypt_columns_alongside_mask_strategies(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_profiles
            connection:
              url: "sqlite:///:memory:"
            retention: "180 days after updated_at"
            primary_key: id
            columns:
              email:
                strategy: encrypt
                encryption_key: "literal:MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="
        """,
    )
    result = invoke(["validate", "--config", str(path)])
    assert result.exit_code == 0
    assert "email -> strategy: encrypt" in result.output
