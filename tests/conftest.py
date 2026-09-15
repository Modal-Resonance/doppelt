from __future__ import annotations

import tempfile
import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa
from testcontainers.community.mysql import MySqlContainer
from testcontainers.community.postgres import PostgresContainer
from typer.testing import CliRunner

from doppelt.cli import app
from tests.providers import EngineProvider

runner = CliRunner()


def invoke(args: list[str]):
    return runner.invoke(app, args)


@pytest.fixture
def unique_table_name() -> str:
    return f"t_{uuid.uuid4().hex}"


@pytest.fixture(scope="session")
def postgres_container():
    with PostgresContainer("postgres:15-alpine", driver="psycopg") as container:
        yield container


@pytest.fixture(scope="session")
def mysql_container():
    with MySqlContainer("mysql:8.0", dialect="pymysql") as container:
        yield container


@pytest.fixture
def db(request):
    """Parametrized `DatabaseProvider`. Use indirectly:

    @pytest.mark.parametrize("db", ALL_PROVIDERS, indirect=True)
    def test_something(db): ...

    Container fixtures are requested lazily (via `getfixturevalue`), not as direct parameters,
    so selecting only `-m sqlite` never pulls up the Postgres/MySQL containers.
    """
    engine_name: str = request.param

    if engine_name == "postgres":
        container = request.getfixturevalue("postgres_container")
        url = container.get_connection_url()
        yield EngineProvider(name="Postgres", url=url, engine=sa.create_engine(url))
    elif engine_name == "mysql":
        container = request.getfixturevalue("mysql_container")
        url = container.get_connection_url()
        yield EngineProvider(name="MySQL", url=url, engine=sa.create_engine(url))
    elif engine_name == "sqlite":
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "doppelt-test.sqlite"
            url = f"sqlite:///{path}"
            yield EngineProvider(name="SQLite", url=url, engine=sa.create_engine(url))
    else:
        raise ValueError(f"unknown database provider: {engine_name!r}")


# Marks are attached here (not inside the `db` fixture) so pytest's `-m postgres`-style
# selection can filter at collection time, before any fixture has run.
ALL_PROVIDERS = [
    pytest.param(name, marks=getattr(pytest.mark, name), id=name)
    for name in ("postgres", "mysql", "sqlite")
]
