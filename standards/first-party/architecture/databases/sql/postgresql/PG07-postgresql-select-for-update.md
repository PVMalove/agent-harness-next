---
id: PG07
title: PostgreSQL SELECT FOR UPDATE
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [postgresql]
tier: production
maturity: theory-only
evidence: []
related: [PG08, PG09, A11]
---
# PostgreSQL SELECT FOR UPDATE

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Use a locking read when a decision depends on current row
state and several statements must share that decision.
Prefer one conditional UPDATE when it can express the
invariant directly.

### Related mechanisms

- [PG08 · PostgreSQL SKIP LOCKED Batch Claims](PG08-postgresql-skip-locked-batch-claims.md)
- [PG09 · PostgreSQL Serializable Transactions](PG09-postgresql-serializable-transactions.md)
- [A11 · Concurrency Control](../../../A11-concurrency-control.md)

## Normative Rules

- Start an explicit transaction before reading.
- Select rows by a stable indexed key and lock them in a
  consistent order.
- Check the returned rows and current values.
- Complete the write and commit before calling remote
  services.

## Boundary Constraints

A row lock protects existing rows until transaction end.
It does not reserve an absent key.
Use a unique constraint for competing inserts.
Ordinary snapshot reads can still see an earlier committed
version while a writer holds the lock.

## Example

```sql
BEGIN;
SET LOCAL lock_timeout = '250ms';
SELECT available FROM stock WHERE sku = 7 FOR UPDATE;
UPDATE stock SET available = available - 2
WHERE sku = 7 AND available >= 2 RETURNING available;
COMMIT;
```

Assume sku is unique.
The client must branch before COMMIT.
If the lookup or update returns no row, roll back the
entire operation.
Put any dependent ledger entry in the same transaction.
The timeout is illustrative.

### Diagnostics

Hold the first transaction open in session A.
In session B issue the same locking read with NOWAIT.
Expect SQLSTATE 55P03 and roll back B.
Repeat without NOWAIT and inspect pg_blocking_pids while B
waits.

### Operational response

After a deadlock or serialization failure discard the
failed transaction.
Reload the full decision in a new bounded attempt.
A lost commit response requires an idempotency lookup
before replay.

| Condition | Choice |
| --- | --- |
| Required row under contention | FOR UPDATE |
| Independent queue items | SKIP LOCKED |
| Invariant across a predicate | Serializable with retry |

## Trade-offs

FOR NO KEY UPDATE can reduce conflicts when no protected
key changes.
Stronger locking increases queue time on a hot row.
Batch locking can amplify that effect.

## Verification Signals

- Verify the final count after competing reservations and a
  rollback.
- Check both affected row counts and wait duration.
- Ensure client cancellation closes the transaction before
  the connection returns to the pool.

### Reference

[PostgreSQL SELECT FOR UPDATE — technical documentation](https://www.postgresql.org/docs/current/explicit-locking.html)

## Anti-Patterns

- Using an autocommit locking read followed by a separate
  update.
- Holding stock locks while waiting for a payment response.
