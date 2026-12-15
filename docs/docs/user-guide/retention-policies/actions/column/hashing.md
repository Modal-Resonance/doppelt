---
id: hashing
title: Hashing
sidebar_position: 3
---

# Hashing

The `hash` column action replaces a column's value with a keyed hash of it (HMAC-SHA256). The same value always gets the same hash under the same key, so you can still join, group or count by a hashed column. For example, you can count how many orders each customer placed after their emails are hashed. This is pseudonymisation: without the key, a hash can't be traced back to its value, but anyone who holds the key can hash a guessed value and compare.

Use hashing when you need to keep telling values apart without keeping the values. Use [masking](masking) when you don't, and [encryption](encryption) when you may need the values back.

---

## Configuration

```yaml
policies:
  - table: "orders"
    connection: "primary_db"
    retention: "2 years after created_at"
    primary_key: "order_id"
    columns:
      customer_email:
        strategy: hash
        hmac_key: "env:DOPPELT_HMAC_KEY"
```

`primary_key` is required when using `hash`. Doppelt reads each due row's current value, hashes it, and writes it back to the same row, so it needs to identify each row. If the table's key spans several columns, list them all: `primary_key: ["tenant_id", "order_id"]`.

---

## The HMAC key

The `hmac_key` field takes the same key source URIs as [encryption's `encryption_key`](encryption#key-source-uris), such as `env:DOPPELT_HMAC_KEY` or `file:/etc/doppelt/hmac.key`.

The key must be **at least 32 bytes**, encoded as base64. A longer key is accepted but isn't stronger. To generate one, run the following command:

```bash
openssl rand -base64 32
```

Use a different key from the one you encrypt with, and keep it as secret as an encryption key. Anyone with the key can hash a guessed email or name and look for it in the table.

---

## Hashed values

A hashed value is stored as text:

```
doppelt-hash:<key id>:<digest>
```

- `<key id>` is 8 hex characters that identify the key. Doppelt computes it from the key, and it reveals nothing about the key. It only serves to notice a change of key, and plays no part in protecting the value. See [Rotating the key](#rotating-the-key).
- `<digest>` is the 64 hex characters of the HMAC-SHA256 of the original value.

A hashed value is always 86 characters long. A NULL value is hashed as the empty string, so every NULL in the column gets the same hash.

---

## Supported column types

Only text columns can be hashed: TEXT, VARCHAR, CHAR and CLOB. Any other type is rejected before any row is touched.

---

## Constraint behaviour

| Constraint | Behaviour |
|-----------|-----------|
| GENERATED ALWAYS | Hard error |
| FOREIGN KEY, nullable | Supported |
| FOREIGN KEY, NOT NULL | Hard error |
| CHECK, nullable | Supported |
| CHECK, NOT NULL | Hard error |
| UNIQUE or PRIMARY KEY | Supported. Different values get different hashes. |

Doppelt checks every hashed column's schema before touching any row.

---

## Column length

A hashed value is 86 characters long, so the column must hold at least 86 characters. For example, `hash` can't be used on a `VARCHAR(64)` column. Doppelt checks this before touching any row.

SQLite doesn't enforce declared lengths, so on SQLite Doppelt prints a warning instead.

---

## Idempotency

A hashed row stays in the due set, because its retention-column value doesn't change, so every `doppelt execute` run reads it again. A value that already starts with `doppelt-hash:` is left as it is, so running `execute` again never hashes a hash. A plain value that happens to start with `doppelt-hash:` is taken as hashed and left as it is too.

`execute` reports how many rows it hashed as **Hashed rows**. Rows whose values were already hashed aren't counted.

---

## Rotating the key

If you change the key, values hashed with the old key keep their old hash, and values hashed from then on get a hash from the new key. The same email then has two different hashes in the column, and joins or counts across the two no longer match. A hash can't be moved to a new key, because the original value is gone.

Doppelt tells the two apart by the key id stored in each value. When `execute` finds values hashed with a key other than the configured one, it leaves them as they are and prints a warning:

```
Warning: column 'customer_email' has 120 values hashed with another key (a1b2c3d4). They are left as they are.
```

If you look up hashed values from your application, hash the value you look for with the key whose id the stored value carries.
