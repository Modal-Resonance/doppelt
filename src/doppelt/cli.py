from __future__ import annotations

import sys
from datetime import UTC, datetime
from importlib.metadata import version as package_version
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from doppelt.models.config import Config, TransformColumnsAction
from doppelt.models.results import (
    ColumnsTransformed,
    Deleted,
    DueCount,
    Failed,
    PolicyResult,
    SoftDeleted,
)
from doppelt.services.decrypt_service import DecryptService
from doppelt.services.policy_service import PolicyService, RowsSpec

app = typer.Typer(help="Open-source automated data retention with built-in privacy controls.")


@app.command()
def version() -> None:
    """Print the installed doppelt version."""
    typer.echo(package_version("doppelt"))


@app.command()
def validate(
    config: Annotated[Path, typer.Option("--config", exists=True, help="Path to the config file.")],
) -> None:
    """Check a config file for syntax and semantic errors. Never connects to a database."""
    try:
        parsed_config = Config.load(config)
    except ValueError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from error

    typer.echo("config is valid")
    _echo_column_actions(parsed_config)


@app.command()
def execute(
    config: Annotated[Path, typer.Option("--config", exists=True, help="Path to the config file.")],
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Report due rows without deleting.")
    ] = False,
    rows: Annotated[
        str | None,
        typer.Option(
            "--rows",
            help="Fetch affected rows instead of just a count: N or OFFSET,N (only if --dry-run present).",
        ),
    ] = None,
    table: Annotated[
        list[str] | None,
        typer.Option(
            "--table", help="Restrict to these tables (only if --dry-run present, repeatable)."
        ),
    ] = None,
) -> None:
    """Run every policy in the config, independently.

    Args:
        config: Path to the config file.
        dry_run: Report each policy's due rows instead of applying its action.
        rows: Sample due rows instead of just their count — `N` or `OFFSET,N`. Requires
            `dry_run`.
        table: Restrict the run to these tables. Requires `dry_run`; repeatable.
    """
    if rows is not None and not dry_run:
        raise typer.BadParameter("--rows requires --dry-run")
    if table and not dry_run:
        raise typer.BadParameter("--table requires --dry-run")

    try:
        rows_spec = None if rows is None else RowsSpec.parse(rows)
    except ValueError as error:
        raise typer.BadParameter(str(error)) from error

    try:
        parsed_config = Config.load(config)
    except ValueError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from error

    policies = parsed_config.policies
    if table:
        known_tables = {p.table for p in policies}
        unknown_tables = [name for name in table if name not in known_tables]
        if unknown_tables:
            raise typer.BadParameter(f"no policy for table(s): {', '.join(unknown_tables)}")
        policies = tuple(p for p in policies if p.table in table)

    now = datetime.now(UTC)
    results = [
        PolicyService(policy, now).execute(dry_run=dry_run, rows_spec=rows_spec)
        for policy in policies
    ]

    console = Console()
    render_results(console, results)

    if any(isinstance(result.outcome, Failed) for result in results):
        # Each policy's own error is already rendered above.
        raise typer.Exit(code=1)


@app.command()
def decrypt(
    config: Annotated[Path, typer.Option("--config", exists=True, help="Path to the config file.")],
    table: Annotated[
        # Single table only, unlike `execute`'s repeatable `--table`: output is one flat CSV
        # stream with one header row.
        str, typer.Option("--table", help="Table whose encrypted columns to decrypt.")
    ],
    connection: Annotated[
        str | None,
        typer.Option(
            "--connection",
            help="Id of the connection to read the table from, when policies place the table "
            "in more than one database.",
        ),
    ] = None,
) -> None:
    """Stream a table to stdout as CSV with encrypted columns decrypted. Never writes."""
    try:
        parsed_config = Config.load(config)
        DecryptService(parsed_config, table, connection).stream_to(sys.stdout)
    except ValueError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from error


def render_results(console: Console, results: list[PolicyResult]) -> None:
    """Print each policy's result, separated by a blank line.

    Args:
        console: Where to print.
        results: One result per policy run, in the order the policies were run.
    """
    for index, result in enumerate(results):
        if index > 0:
            console.print()
        render_result(console, result)


def render_result(console: Console, result: PolicyResult) -> None:
    """Print one policy's result.

    Args:
        console: Where to print.
        result: The outcome of running one policy. It is always printed as a summary table
            showing the table name, time column and retention, plus one or more rows describing
            what happened (e.g. how many rows were deleted, or the error if the run failed).
            Additionally, if the run was `execute --dry-run --rows`, the due rows that were
            fetched are printed below the summary as a second table.
    """
    summary = Table(show_header=False, box=None, pad_edge=False)
    summary.add_column(style="bold")
    summary.add_column()
    retention_rule = result.policy.retention
    summary.add_row("Table", result.policy.table)
    summary.add_row("Time column", retention_rule.column)
    summary.add_row("Retention", retention_rule.duration_description)

    rows: list[dict] | None = None
    match result.outcome:
        case Failed(message):
            summary.add_row("Error", f"[red]{message}[/red]")
        case Deleted(count=count):
            summary.add_row("Deleted rows", str(count))
        case SoftDeleted(count=count):
            summary.add_row("Soft-deleted rows", str(count))
        case ColumnsTransformed(
            encrypted_count=encrypted_count, hashed_count=hashed_count, masked_count=masked_count
        ):
            if encrypted_count is not None:
                summary.add_row("Encrypted rows", str(encrypted_count))
            if hashed_count is not None:
                summary.add_row("Hashed rows", str(hashed_count))
            if masked_count is not None:
                summary.add_row("Masked rows", str(masked_count))
        case DueCount(count=due_count, rows=due_rows):
            summary.add_row("Due rows", str(due_count))
            rows = due_rows

    console.print(summary)

    if rows is not None:
        if not rows:
            console.print("  (no rows in range)")
            return
        rows_table = Table()
        for column_name in rows[0]:
            rows_table.add_column(column_name)
        for row in rows:
            rows_table.add_row(*(str(value) for value in row.values()))
        console.print(rows_table)


def _echo_column_actions(config: Config) -> None:
    """Print each encrypted, hashed or masked column's configured action, as written in the
    config."""
    for policy in config.policies:
        if not isinstance(policy.action, TransformColumnsAction):
            continue
        lines = [f"  {name} -> {action}" for name, action in policy.action.columns.items()]
        if lines:
            typer.echo(f"\n{policy.table}:")
            for line in lines:
                typer.echo(line)


def main() -> None:
    """Entry point for the `doppelt` console script."""
    app()


if __name__ == "__main__":
    main()
