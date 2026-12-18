---
id: PG08
title: PostgreSQL SKIP LOCKED Batch Claims
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [postgresql]
tier: production
maturity: theory-only
evidence: []
related: [PG07, PG02, A10]
---
# PostgreSQL SKIP LOCKED Batch Claims

## Scope

Distribute independent jobs among concurrent workers.
Use a durable lease when processing must continue after the
row locks are released.

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

### Related mechanisms

- [PG07 · PostgreSQL SELECT FOR UPDATE](PG07-postgresql-select-for-update.md)
- [PG02 · PostgreSQL Partial Index Predicates](PG02-postgresql-partial-index-predicates.md)
- [A10 · Outbox, Inbox and Idempotency](../../../A10-outbox-inbox-idempotency.md)

## Normative Rules

- Choose a stable ordering and a bounded batch size.
- Select and mark ownership in one transaction.
- Return only claimed rows.
- Commit before external work.
- Require the current lease token on completion.

## Boundary Constraints

SKIP LOCKED skips conflicting row locks and can return an
incomplete view.
It does not avoid table lock waits or guarantee fairness.
An empty batch can mean that another worker holds all
eligible rows.

## Example

```sql
WITH picked AS (
  SELECT id FROM jobs WHERE state = 'ready'
  AND due_at <= now() ORDER BY due_at, id
  LIMIT 20 FOR UPDATE SKIP LOCKED
)
UPDATE jobs j SET state = 'running', lease_id = $1,
  lease_until = now() + interval '1 minute'
FROM picked p WHERE j.id = p.id RETURNING j.*;
```

Bind a fresh lease ID for each batch.
Use the database clock for expiry.
Size the lease from the slowest supported batch including
completion time.
Index ready rows by due_at and id.
Limit returned payload size.

### Diagnostics

Pause worker A with its claim transaction open.
Start B and compare returned IDs.
Commit A, terminate its process and confirm its jobs remain
leased until the recovery policy allows reassignment.

### Operational response

A reaper conditionally returns expired leases to ready
state.
A late worker must match both job ID and lease ID when
updating.
Check the affected count.
Protect external effects with a stable operation key across
leases.

## Trade-offs

Higher limits amortize claim overhead but increase lease
duration.
A hot locked row can starve while newer work succeeds.
Monitor oldest eligible age separately from throughput.

## Verification Signals

- Verify disjoint active claims, recovery after worker loss
  and rejection of stale completions.
- Explain the claim plan with realistic backlog depth.
- Track lock waits and repeated expirations.

### Reference

[PostgreSQL SKIP LOCKED Batch Claims — technical documentation](https://www.postgresql.org/docs/current/sql-select.html)

## Anti-Patterns

- Using the query for complete financial reports.
- Marking work done using only its job ID after a lease
  change.
