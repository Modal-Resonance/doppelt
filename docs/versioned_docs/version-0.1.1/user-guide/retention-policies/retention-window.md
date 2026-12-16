---
id: retention-window
title: Retention Window
sidebar_position: 2
---

# Retention Window

The `retention` field determines when a row becomes eligible for action:

```
retention: "<n> <unit> after <column>"
```

`<n>` is a positive integer, `<unit>` is a time unit, and `<column>` is a timestamp column in the table. A row is due when:

```
  now  −  value(<column>)  >  n  ×  unit_duration
```

```yaml
retention: "90 days after created_at"
retention: "6 months after last_login"
retention: "2 years after updated_at"
```

---

## Supported units

| Unit |
|------|
| `second` |
| `minute` |
| `hour` |
| `day` |
| `week` |
| `month` |
| `year` |

Both singular and plural are accepted: `1 day` and `1 days` are equivalent.

---

## Timezone

Timestamps are compared in UTC by default. If your database stores timestamps without timezone information and your application writes them in a local timezone, add a `timezone` field:

```yaml
- table: "orders"
  connection: "primary_db"
  retention: "90 days after placed_at"
  timezone: "Europe/Berlin"
  delete_row: true
```

The value must be a valid IANA timezone name (`America/New_York`, `Asia/Tokyo`, `UTC`, etc.). Doppelt uses it when interpreting column values; it does not modify them in the database.
