---
id: P42
title: Python — Shard Routing with SQLAlchemy
audience: [developer, code-review]
languages: [python]
technologies: []
tier: highload
maturity: theory-only
evidence: []
implements: [A58]
related: [C06]
---
# Python — Shard Routing with SQLAlchemy

## Scope

PostgreSQL partitions or independent shards store tenant data.

This design has no verified implementation in the reference set. Test it before adoption.

## Implementation Rules

1. Use declarative partitions for one database.
2. For separate engines resolve ownership from a stable tenant map before opening a session.
3. Reject cross-shard transactions.

## Good Example

[View Python example for P42](references/P42.py.txt)

## Anti-Pattern

Using Python hash() on a string to choose permanent shard ownership.

## Verification

Run routing fixtures in separate processes. Check an unknown tenant and a mixed-shard batch fail before SQL and enforce ownership epochs on writes.
