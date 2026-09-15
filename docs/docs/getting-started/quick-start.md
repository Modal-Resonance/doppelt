---
id: quick-start
title: Quick Start
sidebar_position: 3
---

# Quick Start

This guide walks through a dry-run audit using the SQLite example database bundled in the repository. No external database or credentials required.

## 1. Clone the repository

```bash
git clone https://github.com/Modal-Resonance/doppelt.git
cd doppelt
```

## 2. Sample data

The example database contains two rows in an `employees` table:

```bash
sqlite3 examples/example.db \
  "SELECT id, name, created_at FROM employees;"
```

| id | name | created_at |
|----|------|------------|
| 1 | Ancient Employee | 1930-01-01 00:00:00 |
| 2 | Future Employee | 2200-01-01 00:00:00 |

One employee record is decades in the past; the other is centuries in the future.

## 3. Retention configuration

The policy that governs these rows is defined in `examples/example.yaml`:

```yaml
policies:
  - table: "employees"
    connection:
      url: "sqlite:///examples/example.db"
    retention: "3 years after created_at"
    timezone: "UTC"
    delete_row: true
```

`policies` defines what to enforce: which table, which timestamp column, and what to do when rows expire (`delete_row: true` removes them outright).

## 4. Dry run

Run the audit without touching any data:

```bash
uv run doppelt execute --dry-run --config examples/example.yaml
```

```
Table        employees
Time column  created_at
Retention    3 years
Due rows     1
```

**Due rows** is the count of rows that have exceeded the retention window and are eligible for deletion — in this case, the 1930 employee record. The 2200 record is within the window and is left untouched.

To inspect the actual rows that are due, add `--rows`:

```bash
uv run doppelt execute --dry-run --rows 5 --config examples/example.yaml
```

```
Table        employees
Time column  created_at
Retention    3 years
Due rows     1
┏━━━━┳━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━┓
┃ id ┃ name             ┃ created_at          ┃
┡━━━━╇━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━┩
│ 1  │ Ancient Employee │ 1930-01-01 00:00:00 │
└────┴──────────────────┴─────────────────────┘
```

Drop `--dry-run` to delete the due rows for real.

:::tip Want ongoing visibility instead of a one-off check?
A dry run only tells you what's due right now, and you have to remember to run it. [Notifications](../user-guide/notifications/introduction) give you the same visibility on every `execute` run — including for rows about to become due, not just already-due ones — without touching your data.
:::

## Conclusion

Doppelt gives you a safe way to audit retention compliance before touching production data. You define a policy in YAML — which table, which timestamp column, and how long rows should be kept — then run `execute --dry-run` to see what would be affected. When you're confident in the policy, remove `--dry-run` and Doppelt applies the deletions. This loop (audit → inspect → execute) makes it practical to enforce retention policies consistently without writing one-off SQL.

## Next steps

- [Notifications](../user-guide/notifications/introduction) — get alerted about due or upcoming rows before you enable any deletion, so you can adopt Doppelt gradually without fear of losing data
- [Configuration Reference](../reference/config-schema) — connect to PostgreSQL, MySQL, or MariaDB
- [Writing Retention Policies](../user-guide/writing-retention-policies/introduction) — retention rule syntax and timezone handling
- [CLI Reference](../reference/cli-reference) — `validate`, `execute`, and `decrypt` flags
