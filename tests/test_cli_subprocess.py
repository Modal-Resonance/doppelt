from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tests.conftest import ALL_PROVIDERS
from tests.providers import DatabaseProvider
from tests.subprocess_helper import invoke_subprocess

OLD = "2020-01-01 00:00:00"  # more than 90 days before "now" for the foreseeable future


@pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
def test_subprocess_harness_deletes_due_row(
    tmp_path: Path, db: DatabaseProvider, unique_table_name: str
) -> None:
    """Sanity-checks the subprocess harness itself, independent of any retention-policy behavior."""
    table = unique_table_name
    db.execute(f"CREATE TABLE {table} (id INTEGER, created_at TIMESTAMP)")
    db.execute(f"INSERT INTO {table} (id, created_at) VALUES (1, '{OLD}')")

    config = {
        "policies": [
            {
                "table": table,
                "connection": {"url": db.connection_config().url},
                "retention": "90 days after created_at",
                "timezone": "UTC",
                "delete_row": True,
            }
        ]
    }
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.safe_dump(config))

    exit_code, _stdout, stderr = invoke_subprocess(["execute", "--config", str(config_path)])

    assert exit_code == 0, stderr
    assert db.count_rows(table) == 0
