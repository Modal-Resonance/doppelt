---
id: masking
title: Masking
sidebar_position: 4
---

# Masking

The `mask` column action replaces a column's value with a concealing substitute. Unlike [encryption](encryption), masking is **one-way** — the original value is destroyed and cannot be recovered. Use masking for right-to-erasure and data minimisation requirements where you don't need the data back. To replace values with pseudonyms that can still be joined or grouped, use [hashing](hashing) instead.

---

## Configuration

```yaml
policies:
  - table: "user_profiles"
    connection: "primary_db"
    retention: "180 days after updated_at"
    primary_key: "user_id"          # required only if a column below uses `partial`
    columns:
      full_name:
        strategy: mask
        mask: "partial:0:4:*"
      notes:
        strategy: mask
        mask: null
```

`primary_key` must name a column, or a list of columns, that together uniquely identify each row. It's only required when at least one masked column uses `partial` — see [`primary_key` requirement](#primary_key-requirement) below.

---

## Strategies

| Strategy | Replaces the value with… |
|----------|--------------------------|
| `null` | SQL NULL |
| `empty` | A type-specific zero: `""`, `0`, `false`, epoch timestamp, or nil UUID |
| `literal:<value>` | The exact string you supply, e.g. `literal:REMOVED` |
| `partial:<keep_first>:<keep_last>:<replacement_char>` | The first and last N characters kept, the rest replaced with `<replacement_char>`. Text columns only. |

### Examples

```yaml
columns:
  full_name:
    strategy: mask
    mask: "partial:0:4:*"        # keep last 4 chars: "Jo** ****"
  notes:
    strategy: mask
    mask: null                   # wipe entirely
  status:
    strategy: mask
    mask: "literal:REMOVED"      # fixed replacement
  score:
    strategy: mask
    mask: empty                  # 0 for numeric columns
```

---

## Supported column types

| Column category | `null` / `empty` / `literal` | `partial` |
|------------------|:---:|:---:|
| TEXT, VARCHAR, CHAR, CLOB | ✓ | ✓ |
| INTEGER | ✓ | — |
| NUMERIC, FLOAT | ✓ | — |
| BOOLEAN | ✓ | — |
| TIMESTAMP | ✓ | — |
| UUID | ✓ | — |
| ENUM | ✓ | — |

`partial` derives its output from the column's current value, which only makes sense for text. It's rejected on every other category.

JSON, JSONB, XML, HSTORE, BLOB/BYTEA, INET, ARRAY, and spatial types are not supported and cause a hard error during `doppelt execute`.

---

## Constraint behaviour

Masking's constraint rules are **not the same as [encryption's](encryption#constraint-behaviour)**. Encryption always writes an opaque, randomly-nonced ciphertext, so it can unconditionally reject FOREIGN KEY, CHECK, and PRIMARY KEY columns outright. Masking instead writes a real value in the column's own domain, so whether it's allowed depends on the specific strategy and constraint combination:

| Constraint | Behaviour |
|-----------|-----------|
| GENERATED ALWAYS | Hard error — always |
| FOREIGN KEY, nullable | Supported — any strategy |
| FOREIGN KEY, NOT NULL | Hard error |
| CHECK, NOT NULL | Only `literal:<value>` — supply a value that satisfies the CHECK yourself |
| PRIMARY KEY | Treated the same as any other UNIQUE column (see below); not a hard error |
| NOT NULL boolean | Only `empty` or `literal:<value>` |
| NOT NULL enum | Only `literal:<member>`, and `<member>` must be one of the column's own enum members |
| NOT NULL UNIQUE (or PRIMARY KEY) | Only `literal` or `partial` — `null`/`empty` would write the same value to every row and violate uniqueness |
| NOT NULL, none of the above | Any strategy except `null` |
| Nullable, none of the above | Any strategy |

If a column is nullable, none of the NOT NULL-specific rules above apply — any strategy is allowed (subject to the FOREIGN KEY and column-type checks). Doppelt checks every masked column's schema before touching any row.

---

## Column length

A masked value must fit in its column, the same as for [encryption](encryption#column-length). `literal:<value>` always writes `<value>`, so Doppelt checks it before touching any row.

`partial` keeps the value's length in characters. A replacement character that takes more bytes in UTF-8 than the characters it replaces, such as `é` replacing `a`, can still make the value too long for a column whose limit counts bytes, such as MySQL's `TINYTEXT` and `TEXT`. Doppelt checks each value before writing any row.

SQLite doesn't enforce declared lengths, so on SQLite Doppelt prints a warning instead.

---

## NULL handling

`partial` treats a NULL current value as the empty string — the same as any other value, not a special case. `null`, `empty`, and `literal` don't read the current value at all: they overwrite every due row, NULL or not, with the same fixed output.

---

## `primary_key` requirement {#primary_key-requirement}

`partial` reads each row's current value before computing its output, so it needs `primary_key` to identify rows — the same reason `encrypt` needs it. `null`, `empty`, and `literal` write a fixed value with a single cutoff `UPDATE ... WHERE <retention column> < cutoff` and need no `primary_key`.

A policy that masks a column with `partial` but has no `primary_key` set fails config validation before any row is touched.

---

## Idempotency

A masked row stays in the due set, because its retention-column value doesn't change, so every `doppelt execute` run masks it again. Every mask still leaves the same value in the column, however many times it runs:

- `partial` masked twice gives the same value as masked once, because the characters it kept are kept again and the replaced ones are replaced by the same character.
- `null`, `empty`, and `literal` write the same fixed value again.
