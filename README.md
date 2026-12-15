<img src="https://raw.githubusercontent.com/Modal-Resonance/doppelt/main/docs/static/img/wordmark-green.svg" alt="Doppelt" width="300">

> [!CAUTION]
> This is a very early release of the software mostly for collecting feedback.
> Use it at your own risk. Not yet suitable for production use.

Open-source automated data retention with built-in privacy controls.

Read the [documentation](https://modal-resonance.github.io/doppelt/) to get started.

## Installation

Doppelt requires Python 3.11 or newer. Install it with `pip`, `pipx` or `uv`:

```bash
pip install doppelt
pipx install doppelt
uv tool install doppelt
```

Any of these puts a `doppelt` executable on your `PATH`.

## Quick start with SQLite

The [`examples`](https://github.com/Modal-Resonance/doppelt/tree/v0.1.0/examples) folder of the
repository has a sample SQLite database and a policy for it. To try `doppelt` on it, download both
into an `examples` folder and run a dry-run audit from the folder above it. The policy finds the
database by the relative path `examples/example.db`.

```bash
curl -fsSL --create-dirs -o examples/example.yaml \
  https://raw.githubusercontent.com/Modal-Resonance/doppelt/v0.1.0/examples/example.yaml
curl -fsSL --create-dirs -o examples/example.db \
  https://raw.githubusercontent.com/Modal-Resonance/doppelt/v0.1.0/examples/example.db
doppelt execute --dry-run --config examples/example.yaml
```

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
[Configuration Reference](https://modal-resonance.github.io/doppelt/docs/reference/config-schema#credentials).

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
