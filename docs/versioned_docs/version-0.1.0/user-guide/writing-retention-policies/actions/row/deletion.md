---
id: deletion
title: Deletion
sidebar_position: 1
---

# Deletion

The `delete_row` action deletes the entire row once it falls outside the retention window.

```yaml
policies:
  - table: "user_sessions"
    connection: "primary_db"
    retention: "30 days after created_at"
    delete_row: true
```

Use `--dry-run` to see how many rows would be deleted before committing:

```bash
doppelt execute --dry-run --config config.yaml
```

```
Table        user_sessions
Time column  created_at
Retention    30 days
Due rows     1847
```

Drop `--dry-run` to delete them for real. This operation is not reversible.

---

## Soft deletion {#soft-deletion}

The `soft_delete_row` action updates a column on each due row instead of removing it. Use this when
you need to mark rows as deleted (e.g. set a tombstone timestamp or flip an activity flag) while
keeping the row in the table.

```yaml
policies:
  - table: "user_sessions"
    connection: "primary_db"
    retention: "30 days after created_at"
    soft_delete_row:
      column: deleted_at
      value: "2099-12-31 00:00:00"
```

`column` must exist on the table and accept the given `value`. The `value` field accepts any YAML
scalar — booleans, integers, floats, and strings are passed to the database as their native types
(e.g. `value: true` is sent as a boolean, not the string `"true"`).

`column` can't be a column that a policy on the same table counts its retention from, and no
other policy on the table can write to it. See
[Multiple policies](../../introduction#multiple-policies).

Unlike `delete_row`, soft-deleted rows remain in the table. Doppelt will re-evaluate them on every
run. If the soft-deleted rows should no longer match the retention window (e.g. because your
application updates the column used for `retention` when it sees the mark), they will simply be
skipped. Otherwise, Doppelt will update them again — which is usually harmless but worth keeping
in mind.
