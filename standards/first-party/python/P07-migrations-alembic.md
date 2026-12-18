---
id: P07
title: Python — Alembic Migrations
audience: [developer, code-review]
languages: [python]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P07.py.txt
    kind: code
implements: [A08, A27]
related: [C06]
---
# Python — Alembic Migrations

## Scope

A service upgrades its own SQLAlchemy schema.

## Implementation Rules

1. Load every mapped table into one target metadata collection.
2. Bridge the async connection to Alembic through run_sync and run upgrades once in bootstrap.

## Good Example

[View Python example for P07](references/P07.py.txt)

## Anti-Pattern

Calling create_all on every API startup to hide drift.

## Verification

Check revision IDs and down_revision form one intended head. Upgrade an empty and a previous database and run alembic check on both.
