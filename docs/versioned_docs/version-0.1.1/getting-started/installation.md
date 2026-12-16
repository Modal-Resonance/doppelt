---
id: installation
title: Installation
sidebar_position: 1
---

# Installation

## Requirements

### Python

Doppelt requires **Python 3.11 or newer**. It's a pure-Python package — no separate runtime or native binary to install.

### Operating System

Doppelt is developed and tested on **Linux**. It should run anywhere Python 3.11 or newer does, but macOS and Windows are untested.

### Databases

| Database | Driver (bundled) | Notes |
|----------|-------------------|-------|
| PostgreSQL | `psycopg` (v3) | Tested against PostgreSQL 15 in CI |
| MySQL | `PyMySQL` | Tested against MySQL 8.0 in CI |
| MariaDB | `PyMySQL`, via SQLAlchemy's `mariadb` dialect | Wire-compatible with the MySQL driver; not covered by the test suite |
| SQLite | Python's built-in `sqlite3` | No separate driver needed |

Doppelt connects via [SQLAlchemy](https://www.sqlalchemy.org) — see [Configuration Reference](../reference/config-schema#connections) for connection URL formats. No database extensions or superuser privileges are required — a read-only user is sufficient for dry-run audits. Write access is needed when `delete_row`, `soft_delete_row`, or a column action (`encrypt`, `mask`) is applied outside `--dry-run`.

---

## Installing

Install Doppelt with `pip`, or a tool that manages an isolated environment for it such as [`pipx`](https://pipx.pypa.io) or [`uv`](https://docs.astral.sh/uv/):

```bash
pip install doppelt
```

```bash
pipx install doppelt
```

```bash
uv tool install doppelt
```

Any of these puts a `doppelt` executable on your `PATH`.

Verify the installation:

```bash
doppelt version
```

## Building from source

You need [uv](https://docs.astral.sh/uv/), which manages the virtual environment, dependencies, and the Python interpreter itself:

```bash
git clone https://github.com/Modal-Resonance/doppelt.git
cd doppelt
uv sync
```

Run from source without installing:

```bash
uv run doppelt version
```
