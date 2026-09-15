from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import sqlalchemy as sa

from doppelt.models.config import ConnectionConfig


class DatabaseProvider(Protocol):
    name: str
    engine: sa.Engine

    def connection_config(self) -> ConnectionConfig: ...
    def execute(self, sql: str) -> None: ...
    def count_rows(self, table: str) -> int: ...


@dataclass
class EngineProvider:
    """A `DatabaseProvider` backed by any SQLAlchemy engine + connection URL."""

    name: str
    url: str
    engine: sa.Engine

    def connection_config(self) -> ConnectionConfig:
        return ConnectionConfig(url=self.url)

    def execute(self, sql: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(sa.text(sql))

    def count_rows(self, table: str) -> int:
        with self.engine.connect() as conn:
            return conn.execute(sa.text(f"SELECT COUNT(*) FROM {table}")).scalar_one()
