---
id: cli-reference
title: CLI Reference
sidebar_position: 1
---

# CLI Reference

All commands require `--config <path>` pointing to your YAML configuration file.

```
doppelt validate --config <path>
doppelt execute  --config <path> [options]
doppelt decrypt  --config <path> --table <name>
```

---

## `validate`

Checks the configuration file for syntax errors and policy semantics. Does not connect to any database.

```bash
doppelt validate --config config.yaml
```

Exits `0` on success, `1` if validation fails with a description of the problem.

For each encrypted, hashed or masked column, `validate` also reports its configured action, as the config writes it (e.g. `email -> strategy: hash`, `notes -> mask: null`, `phone -> strategy: encrypt`). To preview actual values, use `execute --dry-run --rows`.

---

## `execute`

Runs all retention policies defined in the configuration. By default (without `--dry-run`) it modifies data — deleting rows, encrypting columns, or masking columns according to each policy.

```bash
doppelt execute --config config.yaml
```

### Flags

#### `--dry-run`

Prints the number of rows affected by each policy without writing anything.

```bash
doppelt execute --dry-run --config config.yaml
```

```
Table        user_sessions
Time column  created_at
Retention    90 days
Due rows     142
```

#### `--rows SPEC`

Only if `--dry-run` present. Fetches actual row data for the affected rows instead of just a count. Results are ordered by the retention column, oldest first.

For a policy with a column action (`encrypt` or `mask`), the affected columns show the value `execute` would write (ciphertext or masked output) instead of the current value.

```bash
# Show up to 20 rows
doppelt execute --dry-run --rows 20 --config config.yaml

# Show 10 rows starting at offset 50
doppelt execute --dry-run --rows 50,10 --config config.yaml
```

:::note
Pagination with `--rows` may drift when rows are concurrently inserted or deleted. It is intended for inspection, not reliable enumeration.
:::

#### `--table <name>`

Only if `--dry-run` present. Restricts execution to the given table. Repeat the flag to include more tables. Works with or without `--rows`.

```bash
doppelt execute --dry-run --rows 5 --table user_sessions --config config.yaml
```

---

## `decrypt`

Streams decrypted column values to stdout as CSV. Does not modify the database. Use this to inspect or recover data that was encrypted by a previous `execute` run.

```bash
doppelt decrypt --table user_profiles --config config.yaml
```

Output format: every column of the table, header row first, with encrypted columns decrypted and everything else passed through unchanged. Only rows with at least one currently-encrypted column are included.

```
user_id,email,name,updated_at
42,alice@example.com,Alice,2020-01-01 00:00:00
43,bob@example.com,Bob,2020-01-01 00:00:00
```

### Flags

#### `--table <name>`

Required. The table whose encrypted columns should be decrypted.

