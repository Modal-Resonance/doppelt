---
id: combining-policies
title: Combining Policies
sidebar_position: 4
---

# Combining Policies

:::caution Coming in v0.6
Stages and the rules on this page are not yet available. This page describes the planned feature.
:::

Several policies can work on the same table, possibly on the same columns, and
a careless combination can break things or leave the data in an unexpected
state. To prevent that, Doppelt checks a few rules when it loads the config,
and rejects the config if any of them is broken. A config that follows them
gives the same result whatever the order of the policies in the file. Apart 
from the rules, Doppelt offers [stages](#stages), which allow you to write related policies
together, with stricter controls.

## Example

An online shop keeps a `customers` table. When a customer closes their account,
the shop doesn't need their data anymore, but it can't drop it right away
either:

- For 30 days, the customer can change their mind and reopen the account. The
row must stay as it is, but hidden from the application.
- For the first year, the shop may still need to contact the customer about an
old order, so it keeps their email and phone. After that, it only needs them in
case of a dispute, so it encrypts them. Encrypted values can be recovered with
`doppelt decrypt` if a dispute arises.
- After 3 years, the period in which a customer can raise a claim is over, so
the email and phone can be erased.
- After 10 years, the period during which tax rules require keeping billing
records is over, and the row can be deleted.

## Stages

Doppelt can run related policies in stages. Stages are policies sharing the
same `table`, `connection`, and retention column (the column used in
`retention`). Written as separate policies, errors would be easier to slip in.
Stages put all the steps in one policy, in the order they happen, so that
Doppelt can check them as a whole.

### Writing a policy with stages

Consider the example above, translated to Doppelt stages:

```yaml
policies:
  - table: "customers"
    connection: "primary_db"
    primary_key: "customer_id"
    stages:
      - retention: "30 days after closed_at"
        soft_delete_row:
          column: "is_active"
          value: false

      - retention: "1 year after closed_at"
        columns:
          email:
            strategy: encrypt
            encryption_key: "env:DOPPELT_AES_KEY"
          phone:
            strategy: encrypt
            encryption_key: "env:DOPPELT_AES_KEY"

      - retention: "3 years after closed_at"
        columns:
          email:
            strategy: mask
            mask: null
          phone:
            strategy: mask
            mask: null

      - retention: "10 years after closed_at"
        delete_row: true
```

All the stages share the same `table`, `connection`, and retention column (`closed_at`).

## Rules

Between policies on the same table:

1. **One retention column, one policy.** Policies targeting the same retention column must be written with [stages](#stages) in a single policy.
2. **One target column, one policy.** A target column is a column that a policy writes to. Each target column is written by one policy only.
3. **Hands off what others read.** No policy writes to a retention column or to a primary key column.

Between the stages of a policy:

4. **Stages go forward in time.** Each stage is due later than the one before it.
5. **Actions go one way.** A column is transformed, then erased, and the row is deleted last. Steps can be skipped, not taken back.

The rules apply to policies on the same table in the same database. Doppelt tells databases apart by their connection url, so use the same url for the same database in every policy.

### 1. One retention column, one policy

Policies on the same table that count from the same column must be written as [stages](#stages) of a single policy.

This config is rejected, because both policies count from `closed_at`:

```yaml
  - table: "customers"
    retention: "1 year after closed_at"
    primary_key: "customer_id"
    columns:
      email:
        strategy: encrypt
        encryption_key: "env:DOPPELT_AES_KEY"

  - table: "customers"
    retention: "10 years after closed_at"
    delete_row: true
```

Policies that count from different columns can stay separate. For "10 years after `closed_at`" and "2 years after `last_login`", which one comes first depends on each row. With rules 2 and 3, both orders give the same result: the row is encrypted, deleted, or both, whichever is due first.

### 2. One target column, one policy

A policy's target columns are the columns it lists under `columns`, which it encrypts, hashes or masks, and the column of its `soft_delete_row` mark. The other columns of the table aren't targets, and any number of policies can share the table. Each target column can belong to one policy only. Within that policy, several stages can write it, following [rule 5](#5-actions-go-one-way).

Two separate policies would both write the column on every run, and the value left in it would depend on which policy comes last in the file.

This config is rejected, because both policies write to `email`:

```yaml
  - table: "customers"
    retention: "1 year after closed_at"
    primary_key: "customer_id"
    columns:
      email:
        strategy: encrypt
        encryption_key: "env:DOPPELT_AES_KEY"

  - table: "customers"
    retention: "2 years after last_login"
    columns:
      email:
        strategy: mask
        mask: null
```

### 3. Hands off what others read

Doppelt reads two kinds of columns to do its work:

- **Retention columns** tell which rows are due. Writing to one changes which rows are due. For example, `mask: empty` on `closed_at` writes 1970-01-01, which makes the row due for every policy on the table, including the one that deletes it.
- **Primary key columns** identify each row, so that Doppelt can find it again when it writes to it. Writing to one breaks that link for every other policy on the table, and for any other table that refers to the row.

Doppelt considers a column a primary key column if it is the table's primary key in the database, or if it appears in the `primary_key` of any policy on the table.

`delete_row` is the one action that removes a primary key, together with the rest of the row.

This config is rejected, because the second policy writes to `closed_at`, which the first one counts its retention from:

```yaml
  - table: "customers"
    retention: "10 years after closed_at"
    delete_row: true

  - table: "customers"
    retention: "6 years after created_at"
    columns:
      closed_at:
        strategy: mask
        mask: empty
```

### 4. Stages go forward in time

Each stage must be due later than the one before it, and all stages must count from the same column.

Doppelt must also be able to tell which of two retentions is longer. "30 days" and "1 month" are the same length in some months and not in others, so Doppelt rejects stages that rely on their order. Use the same unit for both.

### 5. Actions go one way

Each stage takes a column one or more steps along this path:

```mermaid
flowchart LR
    original["<b>Original</b>"] --> transformed["<b>Transformed</b><br/>encrypt, hash, partial"]
    transformed --> erased["<b>Erased</b><br/>null, empty, literal"]
    erased --> erased
    erased --> deleted["<b>Deleted</b><br/>delete_row"]
```

Steps can be skipped, but not taken back:

- **Transformed** happens at most once, as the first write to a column. These strategies read the value, so a second one would read what the first one left, not the original.
- **Erased** can happen any number of times. These strategies replace the value without reading it. A `soft_delete_row` mark writes a fixed value, so it counts as erasing its column. Two stages can write the same mark column with different values, for example `status: archived` and later `status: purged`.
- **Deleted** ends the path for every column, so a stage that deletes rows is the last one. A policy with stages doesn't have to delete rows.

`soft_delete_row` leaves the row in the table, so other stages can follow it, as in the [example](#example).

This config is rejected, because the second stage would hash the encrypted email:

```yaml
    stages:
      - retention: "1 year after closed_at"
        columns:
          email:
            strategy: encrypt
            encryption_key: "env:DOPPELT_AES_KEY"

      - retention: "3 years after closed_at"
        columns:
          email:
            strategy: hash
            hmac_key: "env:DOPPELT_HMAC_KEY"
```

Encryption gives a different result every time, even for equal emails, so their hashes would differ too, and the hash would be useless for finding equal values.

## Late runs

Doppelt writes rows only when it runs. If it hasn't run for a while, a row can
become due for several stages between two runs. Doppelt doesn't then go through
those stages one by one. For each column, it applies only the last due stage
that writes the column, and skips the earlier ones.

For example, take the policy in [Writing a policy with stages](#writing-a-policy-with-stages) and a customer who closed their account 4
years ago, in a database where Doppelt has never run. The stages at 30 days, 1
year and 3 years are all due for that row:

- `is_active` is written only by the 30-day stage, so it is set to `false`.
- `email` and `phone` are written by the 1-year stage, which encrypts them, and
  by the 3-year stage, which erases them. Only the 3-year stage is applied, so
  they are erased without being encrypted first.

The row ends up as it would have if Doppelt had run every day, because erasing
a value replaces it whatever it was, encrypted or not. In the same way, a row
closed 12 years ago is deleted straight away. [Rule 5](#5-actions-go-one-way)
makes sure this always holds: a later stage that writes the same column can
only erase it, or delete the row.
