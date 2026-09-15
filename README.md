<img src="https://raw.githubusercontent.com/Modal-Resonance/doppelt/main/docs/static/img/wordmark-green.svg" alt="Doppelt" width="300">

> [!CAUTION]
> This is a very early release of the software mostly for collecting feedback.
> Use it at your own risk. Not yet suitable for production use.

Open-source automated data retention with built-in privacy controls.

Read the [documentation](https://modal-resonance.github.io/doppelt/) to get started.

## Current scope
- YAML config only.
- `validate` checks a config file for syntax and semantic errors, without connecting to a database.
- `execute` applies each policy's action to the rows past their retention: deleting or
  soft-deleting them, or encrypting, hashing or masking some of their columns. With `--dry-run`,
  it only reports the due rows and writes nothing.
- `decrypt` prints a table as CSV with its encrypted columns decrypted.

## Setup and run
```bash
uv sync
uv run pytest

uv run doppelt validate --config examples/example.yaml
uv run doppelt execute --dry-run --config examples/example.yaml
```

## Quick Start with SQLite

You can try `doppelt` with a sample SQLite database included in the repository:

```bash
# Run a dry-run audit on the example database
uv run doppelt execute --dry-run --config examples/example.yaml

# If you already have the `doppelt` CLI on your PATH (e.g. via `uv tool install .` or a packaged release), the same command is:
doppelt execute --dry-run --config examples/example.yaml
```

### Expected Output
The example database contains two rows in the `employees` table:
1. `Ancient Employee` (created in **1930**) - Should be flagged for deletion.
2. `Future Employee` (created in **2200**) - Should be kept.

The audit report will look like this:

```text
Table        employees
Time column  created_at
Retention    3 years
Due rows     1
```

## Config format

Each policy's `connection` can be defined inline:

```yaml
policies:
  - table: "user_events"
    connection:
      url: "postgresql+psycopg://doppelt_user:s3cr3t@db.internal:5432/myapp"
    retention: "90 days after created_at"
    delete_row: true

doppelt:
  connection:
    url: "sqlite:///:memory:"
```

The username and password go in the URL. If either contains characters such as `@`, `:` or `/`,
write them percent-encoded, as explained in the
[Configuration Reference](docs/docs/reference/config-schema.md#credentials).

If several policies share the same database, name it once under `connections` and reference it by `id`:

```yaml
connections:
  - id: "primary_db"
    url: "postgresql+psycopg://doppelt_user:s3cr3t@db.internal:5432/myapp"

policies:
  - table: "user_events"
    connection: "primary_db"
    retention: "90 days after created_at"
    delete_row: true

  - table: "user_profiles"
    connection: "primary_db"
    retention: "180 days after updated_at"
    timezone: "Europe/Berlin"
    primary_key: "user_id"
    columns:
      email:
        strategy: encrypt
        encryption_key: "env:DOPPELT_AES_KEY"

doppelt:
  connection:
    url: "sqlite:///:memory:"
```

## Rules
- `delete_row: true`, `soft_delete_row`, and `columns` are mutually exclusive; exactly one is required.
- Retention syntax: `<n> <unit> after <timestamp_column>`, where unit is `second(s)`, `minute(s)`, `hour(s)`, `day(s)`, `week(s)`, `month(s)`, or `year(s)`.
- Naive timestamp columns require `timezone` in the policy.
- Table/column/timestamp identifiers may be unquoted (`user_events.created_at`) or double-quoted (`"User Events"."Created At"`).

## Updating the documentation

The user-facing documentation site lives in `docs/`. See [Dev Setup](docs/docs/contributing/dev-setup.md) for how to preview it locally and how it gets deployed.
