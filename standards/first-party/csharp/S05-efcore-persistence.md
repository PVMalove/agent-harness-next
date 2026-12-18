---
id: S05
title: C# — EF Core Persistence
audience:
  - developer
  - code-review
languages:
  - csharp
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S05.cs.txt
    kind: code
implements:
  - A08
related:
  - C06
---
# C# — EF Core Persistence

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A08 · Persistence with an ORM](../architecture/A08-persistence-orm.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [S06 · Unit of Work with EF Core](S06-unit-of-work-efcore.md)
- [S07 · EF Core Migrations](S07-migrations-efcore.md)

EF Core persists aggregate data.

## Implementation Rules

1. Keep EF mappings in infrastructure.
2. Map domain IDs explicitly and configure concurrency
   tokens on mutable rows.
3. Load tracked state for changes and project reads directly
   into response fields.

## Good Example

When two contexts load the same order, the first commit
advances its version.
Treat an update matching zero rows as a conflict and reload
before deciding whether the command still applies.

[View C# example for S05](references/S05.cs.txt)

### Concurrent price edits

#### Arrange

Open two sessions on the same price row.
Load the same version and assign different prices.

#### Exercise the boundary

Commit the first change and inspect the predicate used for
the second update.
Keep the stale session open for comparison.

#### Inspect the outcome

Read from a third session.
The first price remains until a fresh business decision
authorizes another write.

### A08 · Persistence with an ORM

When a bulk update bypasses the tracker, compare the
expected version in SQL and refresh or discard any tracked
copy.
Keep conversions for owned values and identifiers in the
adapter.

Compare the affected row count with the requested
transition.
Verify a stale tracked entity cannot overwrite the new
version during a subsequent flush.

### Review against A08

Choose a persistence strategy per operation.
Reconstitute an aggregate for an invariant-bearing
transition.
Use a direct projection for a read and a conditional
statement for a single guarded mutation.

Explicit projections reduce hidden reads but require
maintenance when fields change.

### Regression check

Save conflicting changes from two contexts.
Verify version advancement, a rejected stale write and fresh
reads after a bulk update.

## Anti-Pattern

Assuming ExecuteUpdate automatically checks the tracked
version or refreshes loaded entities.

## Verification

Run against the target provider.
Capture the update predicate, affected rows and version
returned by a fresh context.
