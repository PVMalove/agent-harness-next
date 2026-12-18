---
id: M01-postgresql-transactions
title: PostgreSQL Transaction Boundaries
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies:
  - postgresql
tier: core
maturity: theory-only
evidence: []
---
# PostgreSQL Transaction Boundaries

## Scope

This standard applies to PostgreSQL database operations across backend services.
Architects and developers must keep transaction scopes short and deterministic.
This document excludes driver-specific ORM APIs and connection pool sizing.

## Normative Rules

1. A service must keep every PostgreSQL transaction scoped to one local unit of work.
2. A service must not perform external network calls while holding an open database transaction.
3. Write paths that require atomicity across tables must execute inside a single explicit transaction.
4. When a transaction fails with a serialization or deadlock error, the caller must handle rollback explicitly before retrying.

## Boundary Constraints

- Read-only queries must not open write locks unless a workflow explicitly requires row locking.
- Every transaction boundary must set or inherit a finite statement timeout.

## Trade-offs

- Keeping network I/O outside transactions requires explicit compensation or outbox patterns, but it avoids lock contention and pool exhaustion.

## Verification Signals

- Code review confirms that HTTP, RPC, and queue I/O occur outside transaction blocks.
- Integration tests verify atomic rollback when one statement inside a multi-step write fails.

## Anti-Patterns

- Opening a transaction at the start of an HTTP handler and committing after an external API call.
- Ignoring rollback errors and reusing a failed connection state.
