---
id: introduction
title: Introduction
sidebar_position: 1
---

# Introduction

A retention policy targets one table and defines two things: which rows are "due" (rows that require action because their retention window is due), and what to do with them (the action). You can have any number of policies across any number of tables and databases.

Exactly one action must be specified per policy — unless the policy only uses [notifications](../notifications/introduction), in which case the action can be omitted entirely.

## Actions

### Row-wise

Row-wise actions operate on the whole row:

- **[`delete_row: true`](actions/row/deletion)** — removes the row entirely once it falls outside the retention window.
- **[`soft_delete_row`](actions/row/deletion#soft-deletion)** — updates a column to a given value instead of deleting them after the retention window (e.g. setting a `deleted_at` timestamp or an `is_active` flag).

### Column-wise

Column-wise actions leave the row in place and transform individual columns:

- **[`columns` / `strategy: encrypt`](actions/column/encryption)** — replaces a column's value with AES-256-GCM ciphertext, recoverable with `doppelt decrypt`.
- **[`columns` / `strategy: hash`](actions/column/hashing)** — replaces a column's value with a keyed hash of it, so equal values still match.
- **[`columns` / `strategy: mask`](actions/column/masking)** — replaces a column's value with a concealing, irreversible substitute (`null`, `empty`, `literal`, or `partial`).

---

## Multiple policies

A config file can contain any number of policies across any number of tables and connections. Policies are evaluated and executed independently, in the order they appear.

```yaml
policies:
  - table: "user_sessions"
    connection: "primary_db"
    retention: "30 days after created_at"
    delete_row: true

  - table: "audit_log"
    connection: "primary_db"
    retention: "1 year after logged_at"
    delete_row: true

  - table: "raw_events"
    connection: "analytics_db"
    retention: "90 days after event_at"
    delete_row: true
```

You can also layer multiple policies on the same table. Row-level and column-level actions are mutually exclusive within a single policy, but two policies can target the same table with different windows and actions, as long as they don't write to the same column (see below):

```yaml
- table: "user_profiles"
  connection: "primary_db"
  retention: "90 days after updated_at"
  primary_key: "user_id"
  columns:
    email:
      strategy: encrypt
      encryption_key: "env:DOPPELT_AES_KEY"

- table: "user_profiles"
  connection: "primary_db"
  retention: "3 years after updated_at"
  delete_row: true
```

This encrypts `email` after 90 days, then deletes the row outright after 3 years.

Policies on the same table must write to different columns. A policy writes to the columns it encrypts or masks, and to the column of its `soft_delete_row` mark. Doppelt rejects the config when the same column of the same table, in the same database, is written by two policies. Every row due for the longer retention is also due for the shorter one, so both policies would write it on every run, and the value left in the column would depend on which policy comes last in the file. For example, encrypting `email` after 90 days and masking it after 2 years isn't possible yet.

No policy can write to a column that a policy on the same table counts its retention from. Writing to it would change which rows are due: `mask: empty` on `created_at` writes 1970-01-01, which makes the row due for every policy on the table, including one that deletes rows.

A safer way to combine several policies on the same table is planned. See [Combining Policies](combining-policies).

---

## Dry-run output

Use `--dry-run` to see how many rows are due without modifying anything:

```bash
doppelt execute --dry-run --config config.yaml
```

```
Table        user_sessions
Time column  created_at
Retention    30 days
Due rows     1847
```

Add `--rows` to fetch actual row data for inspection. See [CLI Reference](../../reference/cli-reference) for the full flag reference.

---

## Things to keep in mind

**Running a policy again doesn't change what it already wrote.** Already-encrypted values are detected by their storage format and skipped, and so are hashed values. Masks write the same value again. See [masking's idempotency](actions/column/masking#idempotency).

**Doppelt keeps no history.** Each run decides what to do from the rows as they are, so it's safe to restart Doppelt or to run it late. An action is never undone: if a row stops being due, for example because the application clears its `closed_at`, its encrypted or masked columns stay as they are.

**Masking is irreversible.** There is no `doppelt decrypt` for masked values. Use encryption if you may need the data back.

**`primary_key` is required whenever a column action reads the row's current value before writing.** That's always true for `encrypt` and `hash`, and true for `mask` only with the `partial` mask. See [masking's `primary_key` requirement](actions/column/masking#primary_key-requirement). It names a column, or a list of columns, that together uniquely identify each row so Doppelt can track per-row state: `primary_key: "user_id"` or `primary_key: ["tenant_id", "user_id"]`. It does not need to be the table's actual primary key, but the columns must be non-null and their combination must be unique.

**Null values.** Encrypted nulls are stored using an internal marker and restored as NULL on decrypt. Masked nulls are replaced with the mask strategy's output for the column type.
