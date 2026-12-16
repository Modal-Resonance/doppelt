---
id: introduction
title: Introduction
sidebar_position: 1
---

# Introduction

Notifications alert operators when a policy's rows are due, or about to become due, for their retention action. They're independent of the action itself — enabling or configuring a notification never changes what happens to the data. A policy can even skip an action entirely and only watch a table:

```yaml
policies:
  - table: "audit_log"
    connection: "primary_db"
    retention: "7 years after created_at"
    notification:
      channel:
        type: stdout
```

A policy must specify an action (`delete_row`, `soft_delete_row`, or `columns`), a `notification`, or both.

Because a notification-only policy never touches data, it's also a low-risk way to get started with Doppelt: point it at a table with only a `notification` block, watch what it reports for a while, and add `delete_row`/`soft_delete_row`/`columns` once you trust the retention rule.

## Channels

Two channels are available:

- **`stdout`** — writes a line to stdout on every `doppelt execute` run where the policy has due (or soon-to-be-due) rows.
- **`webhook`** — sends an HTTP POST with a small JSON payload (`table`, `due_count`, `timing`, `dry_run`, `timestamp`) to a URL. The request times out after 5 seconds by default; set `timeout` (in seconds) on the channel to change it:

```yaml
channels:
  - id: "ops-webhook"
    type: webhook
    url: "https://hooks.example.com/notify"
    timeout: 10
```

A timeout counts as a delivery failure — see [Failure handling](#failure-handling) below.

Channels can be defined inline on the policy, or named once under a top-level `channels:` block and referenced by `id` — the same pattern as [named connections](../../reference/config-schema#connections):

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
```

See the [config reference](../../reference/config-schema#notification-fields) for the full field list.

## Timing

`when` controls how far ahead of the retention cutoff a notification fires:

- `"at time of event"` (default) — fires for rows that are already due, same as the policy's own action would target.
- `"<n> <unit> before"` — fires for rows that will become due within that window, using the same units as [retention syntax](../../reference/config-schema#retention-syntax) (e.g. `"1 day before"`, `"2 hours before"`).

A `"<n> <unit> before"` window also includes rows that are already overdue — an operator asking for "1 day before" warnings will keep seeing already-due rows reported too, not just the ones about to cross the threshold.

:::caution No deduplication
This only matters while there's no [`doppelt serve`](../introduction#server-mode-planned) command yet: `execute` has to be invoked externally (cron, systemd timer, etc.), and every run independently evaluates which rows fall in the notify window with no record of what was already notified. If `execute` runs more often than the granularity of `when` (e.g. hourly cron with `"1 day before"` timing), the same rows will be reported on every run until they're no longer in the window.

This is an accepted trade-off, not a bug, for the current command-line mode. If notification noise matters today, either run `execute` less often, use `"at time of event"` instead of a lead time, or deduplicate on the receiving end (e.g. your webhook handler). Once `serve` ships and owns the schedule directly, this problem goes away.
:::

## Failure handling

A failing channel — a webhook returning a non-2xx response or a network error, for example — is logged as a warning to stderr and otherwise ignored — it never fails the `execute` run, and it never affects the policy's own action (deletion, encryption, etc.), which proceeds independently.
