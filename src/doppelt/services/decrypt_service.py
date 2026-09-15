from __future__ import annotations

import csv
from typing import Any, TextIO

from doppelt.infra.table_repository import TableRepository, make_engine
from doppelt.models.column_info import ColumnInfo
from doppelt.models.column_plan import EncryptColumnPlan
from doppelt.models.config import Config, EncryptColumnConfig, Policy


class DecryptService:
    """Writes a table as CSV, with the values of its encrypted columns decrypted. It only reads
    from the database.

    The encrypted columns are the ones that any policy on the table encrypts. Policies can place
    the table in more than one database, and then `connection_id` chooses which one to read.

    Args:
        config: The loaded config, whose policies tell which columns are encrypted, and with
            which key.
        table_name: The table to decrypt.
        connection_id: The id of the connection to the database that holds the table, or `None`
            if only one database does.
    """

    def __init__(self, config: Config, table_name: str, connection_id: str | None) -> None:
        self._config = config
        self._table_name = table_name
        self._connection_id = connection_id

    def stream_to(self, output: TextIO) -> None:
        """Write the table to `output` as CSV, with the values of its encrypted columns decrypted.

        The first line holds the column names. Only the rows where at least one encrypted column
        holds an encrypted value are written.

        Args:
            output: Where to write the CSV.

        Raises:
            ValueError: No policy encrypts a column of the table, the table is in more than one
                database and `connection_id` isn't set, no policy on the table uses
                `connection_id`, an encrypted column doesn't exist, can't hold encrypted values
                or its encryption key can't be loaded, or a value was encrypted with another
                key.
        """
        policies = self._select_policies()
        encrypt_column_configs = [
            name_and_config
            for policy in policies
            for name_and_config in policy.encrypt_column_configs
        ]
        if not encrypt_column_configs:
            raise ValueError(f"no policy for table {self._table_name!r} has `encrypt` columns")

        repository = TableRepository(make_engine(policies[0].connection), self._table_name)
        column_infos = repository.reflect_columns()
        encrypt_plans = [
            _build_encrypt_plan(name, column_config, self._table_name, column_infos)
            for name, column_config in encrypt_column_configs
        ]
        column_names = [column_info.name for column_info in column_infos]

        writer = csv.writer(output)
        writer.writerow(column_names)
        for row in repository.fetch_all_rows(column_names):
            plans_to_decrypt = [
                plan
                for plan in encrypt_plans
                if row[plan.name] is not None and plan.storage_format.matches(row[plan.name])
            ]
            if not plans_to_decrypt:
                continue
            decrypted_values = {
                plan.name: _decrypt_column_value(plan, row[plan.name]) for plan in plans_to_decrypt
            }
            decrypted_row = {**row, **decrypted_values}
            writer.writerow(_csv_field(decrypted_row[name]) for name in column_names)

    def _select_policies(self) -> list[Policy]:
        """Return the policies on the table, in the database that holds it.

        Raises:
            ValueError: No policy is on the table, the table is in more than one database and
                `connection_id` isn't set, or no policy on the table uses `connection_id`.
        """
        policies = [policy for policy in self._config.policies if policy.table == self._table_name]
        if not policies:
            raise ValueError(f"no policy found for table {self._table_name!r}")

        # A database is told apart by its url, because the same database can be declared once
        # under `connections` and once inline, and the two declarations then differ in `id`.
        if self._connection_id is None:
            urls = list(dict.fromkeys(policy.connection.url for policy in policies))
            if len(urls) > 1:
                raise ValueError(self._describe_several_databases(policies, urls))
            url = urls[0]
        else:
            urls = [
                policy.connection.url
                for policy in policies
                if policy.connection.id == self._connection_id
            ]
            if not urls:
                raise ValueError(
                    f"no policy for table {self._table_name!r} uses the connection "
                    f"{self._connection_id!r}"
                )
            url = urls[0]
        return [policy for policy in policies if policy.connection.url == url]

    def _describe_several_databases(self, policies: list[Policy], urls: list[str]) -> str:
        """Describe the error of a table that `policies` place in the databases at `urls`, and
        how to choose one of them. The message names each database by its connection id, never
        by its url, which can hold a password."""
        connection_ids = [
            next(
                (
                    policy.connection.id
                    for policy in policies
                    if policy.connection.url == url and policy.connection.id is not None
                ),
                None,
            )
            for url in urls
        ]
        message = f"table {self._table_name!r} is in more than one database."
        if None in connection_ids:
            return (
                f"{message} Declare each of their connections under `connections`, with an id, "
                "and choose one with --connection."
            )
        return f"{message} Choose one with --connection: {', '.join(map(repr, connection_ids))}"


def _build_encrypt_plan(
    name: str, column_config: EncryptColumnConfig, table_name: str, column_infos: list[ColumnInfo]
) -> EncryptColumnPlan:
    """Build the plan of an encrypted column.

    Args:
        name: The column's name.
        column_config: The column's `strategy: encrypt` config.
        table_name: The table the column belongs to, for the error message.
        column_infos: The table's columns, as reflected from the database.

    Raises:
        ValueError: The column doesn't exist, can't hold encrypted values, or its encryption key
            can't be loaded.
    """
    column_info = next((info for info in column_infos if info.name == name), None)
    if column_info is None:
        raise ValueError(f"column {name!r} does not exist on table {table_name!r}")
    return EncryptColumnPlan.build(name, column_config, column_info)


def _csv_field(value: Any) -> Any:
    """Prepare a value to be written as a CSV field.

    CSV is a text format and can't hold raw bytes, so the value of a binary column is written as
    hex text. The CSV writer turns any other value into text, and `None` into an empty field.
    """
    if isinstance(value, bytes):
        return value.hex()
    return value


def _decrypt_column_value(plan: EncryptColumnPlan, stored: Any) -> Any:
    """Decrypt a value of the column that `plan` encrypts.

    Raises:
        ValueError: The value was encrypted with another key. The message names the column.
    """
    try:
        return plan.storage_format.decode(stored, plan.encryption_key)
    except ValueError as error:
        raise ValueError(f"column {plan.name!r}: {error}") from error
