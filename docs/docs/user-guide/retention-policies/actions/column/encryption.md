---
id: encryption
title: Encryption
sidebar_position: 2
---

# Encryption

The `encrypt` column action replaces a column's plaintext value with AES-256-GCM ciphertext, in-place. The original data is not deleted — it is recoverable using `doppelt decrypt`. Encryption runs as part of `doppelt execute` when rows fall outside the retention window.

---

## Configuration

```yaml
policies:
  - table: "user_profiles"
    connection: "primary_db"
    retention: "180 days after updated_at"
    primary_key: "user_id"
    columns:
      email:
        strategy: encrypt
        encryption_key: "env:DOPPELT_AES_KEY"
      phone:
        strategy: encrypt
        encryption_key: "env:DOPPELT_AES_KEY"
```

`primary_key` is required when using `encrypt`. It must name a column that uniquely identifies each row (typically the table's primary key). If the table's key spans several columns, list them all: `primary_key: ["tenant_id", "user_id"]`. Doppelt uses it to track which rows have already been encrypted.

---

## Key source URIs

The `encryption_key` field takes a URI that tells Doppelt where to load the key from. The [`hmac_key` of hashing](hashing#the-hmac-key) takes the same URIs.

| URI | Description |
|-----|-------------|
| `env:<VAR>` | Load from environment variable `VAR` |
| `file:<PATH>` | Load from file at `PATH` (whitespace trimmed) |
| `literal:<BASE64>` | Inline base64-encoded key — development and testing only |
| `kms:<KEY_ID>` | AWS KMS (planned) |
| `vault:<PATH>` | HashiCorp Vault (planned) |

The key must be **32 bytes (256 bits)** encoded as base64. To generate one:

```bash
openssl rand -base64 32
```

For production, use `env:` or `file:` so the key is never stored in the config file.

---

## Storage formats

Doppelt encrypts in-place: it overwrites the existing column value with ciphertext. The format depends on the column's data type so that the encrypted value remains valid for the column.

| Column type | Encrypted value |
|-------------|----------------|
| TEXT, VARCHAR, CHAR, CLOB | `doppelt-encrypted:<key id>:<base64>` |
| BYTEA, BLOB | The bytes of `doppelt-encrypted:`, followed by the 4 bytes of the key id and the encrypted bytes |

The key id identifies the key that encrypted the value. Doppelt computes it from the key, and it reveals nothing about the key. It only serves to notice a change of key, and plays no part in protecting the value. In a text column it is written as 8 hex characters. See [Rotating the key](#rotating-the-key).

The encrypted bytes are a 12-byte random nonce, the ciphertext, and a 16-byte GCM authentication tag. In a text column they are stored in base64, and in a binary column they are stored as they are.

### Unsupported column types

These types cannot be encrypted, and `doppelt execute` fails with an error before touching any row. `doppelt execute --dry-run` checks them too.

BOOLEAN, INTEGER, NUMERIC, TIMESTAMP, DATE, UUID, ENUM, SET, INET, ARRAY, and spatial types.

JSON, JSONB, XML, and HSTORE are also not supported yet. The database driver converts these values to a Python `dict` or `list` on read and write, which the encryption code doesn't handle yet.

PostgreSQL's `CHAR(n)` and MySQL and MariaDB's `BINARY(n)` can't be encrypted either. These databases pad every value in such a column to its full length, and return the padding when the value is read. The encrypted value is then always longer than the column. Use `VARCHAR(n)` or `VARBINARY(n)` instead. MySQL and MariaDB's `CHAR(n)`, and SQLite's, can be encrypted.

---

## Constraint behaviour

| Constraint | Behaviour |
|-----------|-----------|
| NOT NULL | Supported — ciphertext is always non-null |
| UNIQUE | Supported — random nonces ensure ciphertexts are unique |
| CHECK | Hard error |
| FOREIGN KEY | Hard error |
| PRIMARY KEY | Hard error |
| GENERATED ALWAYS | Hard error |

If Doppelt detects an unsupported constraint on a column listed for encryption, it exits with an error before modifying any data.

---

## Column length

An encrypted value is longer than the original one. A text value grows to about 4/3 of its length in bytes, plus about 70 characters. A binary value grows by 51 bytes.

If an encrypted value doesn't fit in its column, Doppelt exits with an error before writing any row. Widen the column, for example from `VARCHAR(30)` to `VARCHAR(255)`, and run `execute` again. Doppelt knows the maximum length of:

- Types with a declared length, such as `VARCHAR(n)`, `CHAR(n)` and `VARBINARY(n)`.
- MySQL and MariaDB's `TINYTEXT` (255 bytes), `TEXT` and `BLOB` (65,535 bytes), and `MEDIUMTEXT` (16,777,215 bytes).

SQLite accepts a declared length but doesn't enforce it, so Doppelt stores the whole encrypted value and prints a warning instead.

---

## NULL handling

NULL column values are encrypted using an internal marker and stored as a non-null ciphertext. Decrypting them restores NULL. This means a nullable column can be encrypted without violating NOT NULL constraints that might be added later.

---

## Idempotency

Rows that are already encrypted (their column value starts with `doppelt-encrypted:` or the appropriate format for the column type) are skipped on re-run. It is safe to run `execute` multiple times.

---

## Rotating the key

If you change the key, values encrypted with the old key stay encrypted with it, and values encrypted from then on use the new key. Doppelt doesn't encrypt old values again with the new key.

Doppelt tells the two apart by the key id stored in each value. When `execute` finds values encrypted with a key other than the configured one, it leaves them as they are and prints a warning:

```
Warning: column 'email' has 120 values encrypted with another key (a1b2c3d4). They are left as they are.
```

`doppelt decrypt` fails on a value encrypted with another key, and the error names the column and both key ids. A table whose column holds values encrypted with both keys can't be decrypted with either key.

---

## Decrypting

Use `doppelt decrypt` to inspect or recover encrypted data. It streams the whole table to stdout as CSV, decrypting encrypted columns in place — every other column is passed through as-is. Only rows where at least one configured column is currently encrypted are included; it never modifies the database.

```bash
doppelt decrypt --table user_profiles --config config.yaml
```

```
user_id,email,name,updated_at
42,alice@example.com,Alice,2020-01-01 00:00:00
43,bob@example.com,Bob,2020-01-01 00:00:00
```

See [CLI Reference](../../../../reference/cli-reference#decrypt) for the full flag reference.
