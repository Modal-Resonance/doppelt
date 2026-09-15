---
id: config-schema
title: Configuration Reference
sidebar_position: 2
---

# Configuration Reference

Doppelt reads all its settings from a single YAML file. Pass it to every command with `--config <path>`:

```bash
doppelt execute --dry-run --config /etc/doppelt/config.yaml
```

Run `doppelt validate --config <path>` to check a file for errors before using it in production.

The file has one required top-level block and three optional ones:

```yaml
policies:      # what to enforce on each table
  - ...

connections:   # optional — named connections shared across policies
  - ...

channels:      # optional — named notification channels shared across policies
  - ...

doppelt:       # optional — Doppelt's own internal connection; defaults to sqlite:///:memory:
  connection:
    url: "sqlite:///:memory:"
```

---

## Policies (overview)

Defines what Doppelt enforces — which table, which retention window, and what to do when rows fall outside it. Each policy includes a `connection`, which can be defined inline:

```yaml
policies:
  - table: "user_sessions"
    connection:
      url: "postgresql+psycopg://doppelt_user:s3cr3t@db.internal:5432/myapp"
    retention: "90 days after created_at"
    delete_row: true

  - table: "user_profiles"
    connection:
      url: "postgresql+psycopg://doppelt_user:s3cr3t@db.internal:5432/myapp"
    retention: "180 days after updated_at"
    primary_key: "user_id"
    columns:
      email:
        strategy: encrypt
        encryption_key: "env:DOPPELT_AES_KEY"
```

See [Writing Retention Policies](../user-guide/writing-retention-policies/introduction) for the retention rule syntax and a full explanation of the available actions (`delete_row`, `soft_delete_row`, `encrypt`, `mask`).

Several policies can target the same table, but each column of a table can be written by only one policy, and no policy can write to a column that a policy on the same table uses for its retention. See [Multiple policies](../user-guide/writing-retention-policies/introduction#multiple-policies).

A policy's action is optional as long as `notification` is set — see [Notifications](../user-guide/notifications/introduction) for operator-facing alerts about rows approaching or past their retention window.

---

## Main (overview)

Doppelt's own internal connection, used to track execution state. This section is **optional** — it defaults to `sqlite:///:memory:`, which works for most setups and requires no extra configuration.

To persist state across runs, provide an explicit file path:

```yaml
doppelt:
  connection:
    url: "sqlite:////var/lib/doppelt/state.db"
```

---

## Named Connections (overview)

If multiple policies target the same database, you can name the connection once and reference it by `id` to avoid repeating credentials:

```yaml
connections:
  - id: "primary_db"
    url: "postgresql+psycopg://doppelt_user:s3cr3t@db.internal:5432/myapp"

  - id: "analytics_db"
    url: "mysql+pymysql://reader:r34der@analytics.internal:3306/events"

policies:
  - table: "user_sessions"
    connection: "primary_db"
    retention: "90 days after created_at"
    delete_row: true

  - table: "raw_events"
    connection: "analytics_db"
    retention: "30 days after event_at"
    delete_row: true
```

Connection URLs are [SQLAlchemy URLs](https://docs.sqlalchemy.org/en/20/core/engines.html#database-urls), not JDBC URLs — the driver must be given explicitly (`+psycopg`, `+pymysql`), since Doppelt only bundles those two drivers:

| Database | URL |
|----------|-----|
| PostgreSQL | `postgresql+psycopg://host:5432/database` |
| MySQL | `mysql+pymysql://host:3306/database` |
| MariaDB | `mariadb+pymysql://host:3306/database` |
| SQLite | `sqlite:///path/to/database.db` (relative) or `sqlite:////absolute/path/to/database.db` |
| SQLite in-memory | `sqlite:///:memory:` |

---

## Named Channels (overview)

A `notification` alerts operators when a policy's rows are due (or about to become due), independently of whatever action the policy takes. Channels can be named once and referenced by `id`, or defined inline on the policy:

```yaml
channels:
  - id: "ops-webhook"
    type: webhook
    url: "https://hooks.example.com/notify"

policies:
  - table: "user_sessions"
    connection: "primary_db"
    retention: "90 days after created_at"
    delete_row: true
    notification:
      channel: "ops-webhook"
      when: "1 day before"

  - table: "audit_log"
    connection: "primary_db"
    retention: "7 years after created_at"
    notification:               # no action — this policy only watches the table
      channel:
        type: stdout
```

See [Notifications](../user-guide/notifications/introduction) for channel types and timing, including the accepted duplicate-notification behavior when `execute` runs more often than the `when` window.

---

## Field reference

### `policies[]`

A list of retention policies.

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `table` | string | yes | Table to apply the policy to |
| `connection` | string **or** object | yes | Inline connection config (see below), or the `id` of a named connection from `connections[]` |
| `retention` | string | yes | Retention rule — see [syntax](#retention-syntax) |
| `timezone` | string | no | IANA timezone for naive timestamps, e.g. `Europe/Berlin` |
| `delete_row` | boolean | conditional | `true` to delete due rows; mutually exclusive with `soft_delete_row` and `columns` |
| `soft_delete_row` | object | conditional | Updates a column on due rows; mutually exclusive with `delete_row` and `columns` — see [below](#soft_delete_row-fields) |
| `columns` | map | conditional | Per-column actions; mutually exclusive with `delete_row` and `soft_delete_row` |
| `primary_key` | string or list of strings | required when `columns` contains `encrypt`, `hash`, or a `mask` column using `partial` | Column, or columns, used to track per-row state while reading-then-writing. The columns must be non-null and their combination unique |
| `notification` | object | conditional | Operator alert for due/upcoming rows; see [below](#notification-fields). At least one of an action (`delete_row`/`soft_delete_row`/`columns`) or `notification` is required |

#### Inline connection

`connection` accepts an inline object instead of a named reference:

```yaml
connection:
  url: "postgresql+psycopg://doppelt_user:s3cr3t@db.internal:5432/myapp"
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `url` | string | yes | SQLAlchemy connection URL, including the username and password if the database needs them |

##### Credentials

The username and password go in the URL, between `://` and the host, separated by `:` and followed by `@`:

```
postgresql+psycopg://<username>:<password>@<host>:<port>/<database>
```

If the username or password contains any of the characters `@ : / ? # [ ] %` or a space, write it percent-encoded, otherwise the URL is read incorrectly. For example, the password `p@ss/w:rd` is written `p%40ss%2Fw%3Ard`:

```yaml
connection:
  url: "postgresql+psycopg://doppelt_user:p%40ss%2Fw%3Ard@db.internal:5432/myapp"
```

To encode a password, run:

```bash
python3 -c 'import sys, urllib.parse; print(urllib.parse.quote_plus(sys.argv[1]))' 'p@ss/w:rd'
```

##### SQLAlchemy URL formats

| Database | URL |
|----------|-----|
| PostgreSQL | `postgresql+psycopg://host:5432/database` |
| MySQL | `mysql+pymysql://host:3306/database` |
| MariaDB | `mariadb+pymysql://host:3306/database` |
| SQLite file | `sqlite:///path/to/database.db` (relative) or `sqlite:////absolute/path/to/database.db` |
| SQLite in-memory | `sqlite:///:memory:` |

#### Named reference

Alternatively, supply the `id` of a connection defined in [`connections[]`](#connections):

```yaml
connection: "primary_db"
```

#### `policies[].soft_delete_row` {#soft_delete_row-fields}

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `column` | string | yes | Column to update on each due row |
| `value` | scalar | yes | Value to write; any YAML scalar — boolean, integer, float, or string |

#### `policies[].notification` {#notification-fields}

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `channel` | string **or** object | yes | The `id` of a named channel from `channels[]`, or an inline channel object |
| `when` | string | no | `"at time of event"` (default) or `"<n> <unit> before"`, using the same units as [retention syntax](#retention-syntax) |

Inline channel object:

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `type` | `stdout` \| `webhook` | yes | Which channel to use |
| `url` | string | required when `type: webhook` | Destination URL for the HTTP POST |
| `timeout` | number | no | Request timeout in seconds for `type: webhook`; default `5.0`. Ignored for `type: stdout` |
| `id` | string | no | Only meaningful in `channels[]`; ignored on an inline channel |

See [Notifications](../user-guide/notifications/introduction) for the payload shape and delivery guarantees.

#### Retention syntax

```
<n> <unit> after <column>
```

| Unit |
|------|
| `second` / `seconds` |
| `minute` / `minutes` |
| `hour` / `hours` |
| `day` / `days` |
| `week` / `weeks` |
| `month` / `months` |
| `year` / `years` |

#### `policies[].columns`

A map from column name to column action. Each entry has the following fields:

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `strategy` | `encrypt` \| `hash` \| `mask` | yes | Which action to apply |
| `encryption_key` | string | required when `strategy: encrypt` | Key source URI — see [key source URIs](#key-source-uris) |
| `hmac_key` | string | required when `strategy: hash` | Key source URI — see [key source URIs](#key-source-uris) |
| `mask` | string | required when `strategy: mask` | Mask strategy — see [mask strategies](#mask-strategies) |

##### Key source URIs

| URI | Description |
|-----|-------------|
| `env:<VAR>` | Load from environment variable `VAR` |
| `file:<PATH>` | Load from file at `PATH` (whitespace trimmed) |
| `literal:<BASE64>` | Inline base64-encoded key — development and testing only |
| `kms:<KEY_ID>` | AWS KMS (planned) |
| `vault:<PATH>` | HashiCorp Vault (planned) |

The key is encoded as base64. An `encryption_key` must be exactly **32 bytes (256 bits)**, and an `hmac_key` at least **32 bytes**.

##### Mask strategies

| Strategy | Description |
|----------|-------------|
| `null` | SQL NULL |
| `empty` | Type-specific zero: `""`, `0`, `false`, epoch, nil UUID |
| `literal:<value>` | The exact string you supply |
| `partial:<keep_first>:<keep_last>:<replacement_char>` | Keep first and last N characters; replace the rest with `<replacement_char>`. Text columns only. |

##### Supported column types for `encrypt`

| Column type | Storage format |
|-------------|---------------|
| TEXT, VARCHAR, CHAR, CLOB | `doppelt-encrypted:<key id>:<base64>` |
| BYTEA, BLOB | The bytes of `doppelt-encrypted:`, the 4-byte key id, and the encrypted bytes |

BOOLEAN, INTEGER, NUMERIC, TIMESTAMP, DATE, UUID, ENUM, SET, INET, ARRAY, and spatial types are not supported and cause a hard error. JSON, JSONB, XML, and HSTORE aren't wired up end-to-end yet either — see [Encryption](../user-guide/writing-retention-policies/actions/column/encryption#unsupported-column-types) for why.

##### Constraint behaviour for `encrypt`

| Constraint | Behaviour |
|-----------|-----------|
| NOT NULL | Supported |
| UNIQUE | Supported (random nonces ensure uniqueness) |
| CHECK | Hard error |
| FOREIGN KEY | Hard error |
| PRIMARY KEY | Hard error |
| GENERATED ALWAYS | Hard error |

##### `hash`

`hash` writes `doppelt-hash:<key id>:<digest>`, where `<digest>` is the HMAC-SHA256 hex digest of the original value. The value is 86 characters long. Text columns only. See [Hashing](../user-guide/writing-retention-policies/actions/column/hashing) for its constraint behaviour.

---

### `doppelt` (optional)

Doppelt's internal connection for tracking execution state. Omit this section to use the default (`sqlite:///:memory:`).

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `doppelt.connection.url` | string | no | SQLAlchemy URL; defaults to `sqlite:///:memory:` |
| `doppelt.connection.user` | string | no | Database username |
| `doppelt.connection.password` | string | no | Database password |

---

### `connections[]` (optional) {#connections}

A list of named database connections. Only needed when multiple policies share the same database and you want to avoid repeating credentials. Each connection can be referenced by `id` in `policies[].connection`.

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `id` | string | yes | Unique identifier; referenced by `policies[].connection` |
| `url` | string | yes | SQLAlchemy connection URL |
| `user` | string | no | Database username |
| `password` | string | no | Database password |

---

### `channels[]` (optional) {#channels}

A list of named notification channels. Only needed when multiple policies share the same destination and you want to avoid repeating it. Each channel can be referenced by `id` in `policies[].notification.channel`.

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `id` | string | yes | Unique identifier; referenced by `policies[].notification.channel` |
| `type` | `stdout` \| `webhook` | yes | Which channel to use |
| `url` | string | required when `type: webhook` | Destination URL for the HTTP POST |
| `timeout` | number | no | Request timeout in seconds for `type: webhook`; default `5.0`. Ignored for `type: stdout` |

---

## Complete example

```yaml
channels:
  - id: "ops-webhook"
    type: webhook
    url: "https://hooks.example.com/notify"

policies:
  - table: "user_sessions"
    connection:
      url: "postgresql+psycopg://doppelt_user:s3cr3t@db.internal:5432/myapp"
    retention: "90 days after created_at"
    delete_row: true
    notification:
      channel: "ops-webhook"
      when: "1 day before"

  - table: "user_profiles"
    connection:
      url: "postgresql+psycopg://doppelt_user:s3cr3t@db.internal:5432/myapp"
    retention: "180 days after updated_at"
    timezone: "Europe/Berlin"
    primary_key: "user_id"
    columns:
      email:
        strategy: encrypt
        encryption_key: "env:DOPPELT_AES_KEY"
      phone:
        strategy: encrypt
        encryption_key: "env:DOPPELT_AES_KEY"
      notes:
        strategy: mask
        mask: null

  - table: "raw_events"
    connection:
      url: "mysql+pymysql://reader:r34der@analytics.internal:3306/events"
    retention: "30 days after event_at"
    delete_row: true
```
