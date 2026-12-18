---
id: P17
title: Python — PostgreSQL with asyncpg
audience:
  - developer
  - code-review
languages:
  - python
technologies:
  - postgresql
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P17.py.txt
    kind: code
implements:
  - A21
  - A11
related:
  - C06
---
# Python — PostgreSQL with asyncpg

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A21 · PostgreSQL as a System of Record](../architecture/A21-data-store-postgresql.md)
- [A11 · Concurrency Control](../architecture/A11-concurrency-control.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [P05 · Asynchronous SQLAlchemy Mapping](P05-sqlalchemy-orm.md)

An asyncpg-backed repository competes for rows.

- [PG07 · PostgreSQL SELECT FOR UPDATE](../architecture/databases/sql/postgresql/PG07-postgresql-select-for-update.md)
- [PG09 · PostgreSQL Serializable Transactions](../architecture/databases/sql/postgresql/PG09-postgresql-serializable-transactions.md)

## Implementation Rules

1. Build the PostgreSQL async engine once per host using
   postgresql+asyncpg.
2. Budget pool_size and max_overflow across processes.
3. Configure acquisition and statement timeouts separately.
4. Use parameterized conditional writes and inspect the returned row.
5. Acquire transaction advisory locks only inside the owning
   transaction.

## Good Example

A versioned update returns the new revision for one winner.
No returned row requires an explicit missing-versus-conflict policy.
For independent queue rows use FOR UPDATE SKIP LOCKED inside the claim
transaction and commit before network IO.

[View Python example for P17](references/P17.py.txt)

### Contended claim query

#### Arrange

Seed ready jobs with identical timestamps and a deterministic ID tie
breaker.
Hold the first row lock in session A.

#### Exercise the boundary

Claim a bounded batch in session B and inspect its plan and lock
waits.
Commit the claim before leaving the database.

#### Inspect the outcome

Release A and poll again.
Previously skipped work remains eligible and committed claims cannot
be stolen before expiry.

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
Verify the loser can distinguish an absent row from a stale revision
and cannot retry with stale inputs.

## Anti-Pattern

Taking a session advisory lock and returning that connection to the
pool without unlocking it.

## Verification

Exhaust the pool under a short deadline, race two updates and cancel a
lock holder.
Inspect checked-out connections after each operation and prove a
rolled-back lock can be acquired by the next session.
