---
id: S57
title: C# — Outbox Retention and PostgreSQL Tuning
audience: [developer, code-review]
languages: [csharp]
technologies: [postgresql]
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S57.cs.txt
    kind: code
implements: [A67, A21]
related: [C06]
---
# C# — Outbox Retention and PostgreSQL Tuning

## Scope

A PostgreSQL-backed .NET outbox accumulates completed records.

## Implementation Rules

1. Prune only confirmed records beyond the replay horizon.
2. Limit each transaction and honor active leases.
3. Measure HOT updates and vacuum lag before changing fillfactor or autovacuum.

## Good Example

[View C# example for S57](references/S57.cs.txt)

## Anti-Pattern

Deleting by creation time alone or treating fillfactor 80 as a universal default.

## Verification

Run pruning during partial lease confirmation. Verify every unsent row survives and compare dead tuples and write volume before tuning.
