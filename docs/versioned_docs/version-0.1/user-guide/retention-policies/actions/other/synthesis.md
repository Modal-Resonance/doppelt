---
id: synthesis
title: Synthetic Data
sidebar_position: 1
---

# Synthetic Data

:::caution Coming in v0.6
Synthetic data is not yet available. This page describes the planned feature.
:::

Synthetic data is complementary to the [Row](../row/deletion) and [Column](../column/encryption) actions: it operates at the table level, building a statistical model of your data over time so that when rows are eventually deleted, the knowledge they contained is not lost entirely.

Synthetic data lets you delete rows without losing the knowledge they contained. Unlike [masking](../column/masking), which replaces individual column values in-place, synthesis trains a statistical model on your table over time.

Use synthetic data when you need to honour retention and deletion requirements but still want a realistic dataset available for development, testing, or analytics.

---

## How it works

Two operations run independently:

- **Training** — `doppelt synthesize` (or `doppelt serve` on a schedule) periodically retrains the model on the current table contents. The model captures the statistical shape of your data: value distributions, correlations between columns, and so on.
- **Deletion** — `doppelt execute` deletes expired rows as usual, but only if the configured conditions are met. If synthetic data does not yet exist, deletion is blocked and an error is logged for that policy.

---

## Configuration

Synthesis adds two new keys to a policy: a `synthesize` block and an expanded `delete_row` block with a `conditions` clause.

```yaml
policies:
  - table: user_sessions
    connection: primary_db
    retention: 90 days after created_at

    synthesize:
      schedule: weekly
      preprocess:
        postal_code: "partial:2:0:*"   # keep only the first 2 digits, e.g. the province
        ssn: exclude                   # never feed to model

    delete_row:
      conditions:
        synthetic_data_exists: true
```

A policy that has a `synthesize` block can't use the plain `delete_row: true`. Its `delete_row` must say whether deletion waits for a trained model: `synthetic_data_exists: true` deletes rows only once a model exists, and `synthetic_data_exists: false` deletes them whether or not one exists. See [Deletion conditions](#deletion-conditions).

---

## Pre-processing columns

Before training, doppelt can transform the columns listed under `preprocess`, so the model never learns raw sensitive values.

| Transform | Effect |
|-----------|--------|
| `exclude` | The column is left out of the training set, and out of the sampled rows. |
| `partial:<keep_first>:<keep_last>:<replacement_char>` | The model learns from the characters that are kept. For example, the first two digits of a Spanish or French postal code give the province or département, so `partial:2:0:*` lets the model learn how rows spread across regions, and how that relates to other columns, without seeing full postal codes. Text columns only. |
| `null`, `empty`, `literal:<value>` | The model learns nothing from the column, the same as `exclude`, but the sampled rows still have it, filled with that value. Use these when the samples must keep every column of the table, for example to load them into a test database with the same schema. |

These are written the same way as the [mask strategies](../column/masking), and behave the same way.

[Hashing](../column/hashing) isn't offered, for two reasons. A hashed email or name is close to unique, so the model learns almost nothing from it. And the model could copy real hashes into the sampled rows, which anyone holding the key can link back to the original values by hashing candidates.

Columns not listed are included as-is.

This is independent of any masking or encryption configured in the same policy. A column can be partially masked before training *and* masked at deletion time — the two configs do not interfere.

---

## Deletion conditions

The `conditions` block under `delete_row` controls when deletion is allowed to proceed.

### Require synthetic data (recommended)

```yaml
delete_row:
  conditions:
    synthetic_data_exists: true
```

Deletion runs only if the model has been successfully trained at least once for this table. If not, doppelt logs an error for that policy and moves on to the next one.

### Delete without synthetic data

If you intentionally want to delete rows without a trained model — accepting that the data is gone permanently — set the condition explicitly:

```yaml
delete_row:
  conditions:
    synthetic_data_exists: false
```

This makes the intent unambiguous in your configuration.

---

## Planned conditions

| Condition | Behaviour |
|-----------|-----------|
| `synthetic_data_exists: true` | Block deletion until a model exists (v0.6) |
| `model_age: <duration>` | Also require the model to have been trained within the given period, e.g. `7d` (future) |

---

## CLI

| Command | Description |
|---------|-------------|
| `doppelt synthesize` | One-shot: trains the model for all configured tables now |
| `doppelt serve` | Continuous mode: runs synthesis on the configured schedule automatically |

---

## Schedule

The `schedule` key accepts common time-based values (`daily`, `weekly`, `monthly`). Volume-based and event-based scheduling will be documented when available.
