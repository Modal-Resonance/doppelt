---
id: introduction
title: Introduction
sidebar_position: 0
---

# User Guide

Doppelt can operate in two modes:

## Command-line mode

In command-line mode, you invoke `doppelt` directly to execute a set of policies defined in a YAML configuration file. This is the current, fully-supported mode.

```bash
doppelt execute --config /etc/doppelt/config.yaml
```

This reads every policy in the config, connects to each database, identifies rows outside their retention window, and applies the configured action (delete, encrypt, mask, or soft-delete). Add `--dry-run` to audit without writing anything:

```bash
doppelt execute --dry-run --config /etc/doppelt/config.yaml
```

```
Table        user_sessions
Time column  created_at
Retention    90 days
Due rows     142
```

Common entry points:
- [Quick Start](../getting-started/quick-start) — run your first audit against a local SQLite database
- [Writing Retention Policies](writing-retention-policies/introduction) — define what to do with expired rows
- [CLI Reference](../reference/cli-reference) — all flags and subcommands
- [Configuration Reference](../reference/config-schema) — complete YAML schema

## Server mode (planned)

In server mode (`doppelt serve`), Doppelt runs as a long-lived process and applies policies on a schedule — no human invocation required. This is planned for a future release and is not yet implemented.

```bash
# Coming in a future release
doppelt serve --config /etc/doppelt/config.yaml
```

In this mode, Doppelt checks for due rows periodically and applies the configured actions automatically. Useful for production deployments where you want retention enforced without scheduling external cron jobs.

## Audit logs

:::caution Coming in v0.6
Audit logs are not yet available. This section describes the planned feature.
:::

Doppelt will write an audit log of every deletion and column transformation it carries out: which policy ran, on which table, what it did to which rows, and when. Kept in storage that can't be altered afterwards, the log serves as evidence that the retention policies were enforced, as the accountability principle of the GDPR requires ([Article 5(2)](https://eur-lex.europa.eu/eli/reg/2016/679/oj)).

Until then, `doppelt execute` prints a summary for each policy with the number of rows it deleted, encrypted, hashed or masked.
