---
id: S17
title: C# — PostgreSQL with Npgsql
audience:
  - developer
  - code-review
languages:
  - csharp
technologies:
  - postgresql
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S17.cs.txt
    kind: code
implements:
  - A21
  - A11
related:
  - C06
---
# C# — PostgreSQL with Npgsql

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A21 · PostgreSQL as a System of Record](../architecture/A21-data-store-postgresql.md)
- [A11 · Concurrency Control](../architecture/A11-concurrency-control.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [S05 · EF Core Persistence](S05-efcore-persistence.md)

Npgsql connects EF Core to PostgreSQL.

- [PG07 · PostgreSQL SELECT FOR UPDATE](../architecture/databases/sql/postgresql/PG07-postgresql-select-for-update.md)
- [PG08 · PostgreSQL SKIP LOCKED Batch Claims](../architecture/databases/sql/postgresql/PG08-postgresql-skip-locked-batch-claims.md)

## Implementation Rules

1. Reuse a configured NpgsqlDataSource per connection pool.
2. Dispose commands, readers and connections promptly.
3. Bind typed parameters and keep all transactional commands on one
   connection.

## Good Example

A worker claims a bounded batch with row locking.
Commit the claim before performing slow network calls and require the
claim token on completion.

[View C# example for S17](references/S17.cs.txt)

### Contended claim query

#### Arrange

Seed ready jobs with identical timestamps and a deterministic ID tie
breaker.
Hold the first row lock in session A.

#### Exercise the boundary

Claim a bounded batch in session B and inspect its plan and lock waits.
Commit the claim before leaving the database.

#### Inspect the outcome

Release A and poll again.
Previously skipped work remains eligible and committed claims cannot be
stolen before expiry.

### A21 · PostgreSQL as a System of Record

Choose indexes from the equality prefix, sort order and continuation
predicate of the real query.
Compare estimated and actual rows on representative data.
Budget the sum of all host connection pools.

Connect with runtime credentials and prove that schema mutation fails.
Test the critical uniqueness or conservation rule with concurrent
sessions.

### A11 · Concurrency Control

Use a deterministic lock order for a batch.
A queue can skip another worker's locked item.
A balance check cannot treat that locked item as missing.
Use transaction advisory locks only when all writers participate.

Interleave two transactions at the read boundary.
Verify the loser can distinguish an absent row from a stale revision and
cannot retry with stale inputs.

### Review against A21

List the owning service, migration identity and runtime identities for
each database.
Choose isolation per invariant and record how serialization failures
restart the complete operation.

Stronger isolation can abort transactions.
Retry the whole operation only when safe.

## Anti-Pattern

Opening a new pool per request or persisting a session-level advisory
lock across pooled borrowers.

## Verification

Hold a conflicting lock from a second session.
Observe wait time, claim ownership and pool recovery after cancellation.
