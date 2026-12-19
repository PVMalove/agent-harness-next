---
id: PG09
title: PostgreSQL Serializable Transactions
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [postgresql]
tier: production
maturity: theory-only
evidence: []
related: [PG07, A11, SD05]
---
# PostgreSQL Serializable Transactions

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Use SERIALIZABLE when concurrent decisions over a predicate
can violate an invariant even though the writers update
different rows.
Check whether a database constraint can enforce the rule more
directly.

### Related mechanisms

- [PG07 · PostgreSQL SELECT FOR UPDATE](PG07-postgresql-select-for-update.md)
- [A11 · Concurrency Control](../../../A11-concurrency-control.md)
- [SD05 · Idempotent Commands and Ambiguous Commit Results](../../../system-design/SD05-idempotent-commands-and-ambiguous-commit-results.md)

## Normative Rules

- Run every transaction participating in the invariant at the
  required isolation level or provide equivalent coordination.
- Read the complete decision set inside the transaction.
- Handle serialization failures from every statement including
  COMMIT.

## Boundary Constraints

A stable snapshot alone can permit write skew.
Serializable execution can abort a participant to prevent an
inconsistent history.
Reading successfully does not mean the transaction can publish
an irreversible result yet.

## Example

```sql
BEGIN ISOLATION LEVEL SERIALIZABLE;
UPDATE on_call SET active = false
WHERE team_id = 7 AND member_id = 42 AND active
AND (SELECT count(*) FROM on_call
     WHERE team_id = 7 AND active) > 1
RETURNING member_id;
COMMIT;
```

Assume one row per team member.
Two members concurrently attempt to leave a two-person
rotation.
A zero-row update is a business outcome.
SQLSTATE 40001 requires a new transaction with a fresh
snapshot.

### Diagnostics

Start both transactions before committing either change.
Record statement and commit outcomes.
Compare with REPEATABLE READ on isolated data.
Check the remaining active count from a third connection after
both sessions end.

### Operational response

Catch 40001 at the unit-of-work boundary.
Roll back and rerun the entire decision with bounded jitter
and the original operation ID.
Stop at the caller deadline.
Defer messages through a transactional outbox.

## Trade-offs

Serialization can avoid explicit coarse locks but adds
tracking and retries.
Long scans and long transactions can raise conflict rates.
Narrow indexed predicates can reduce unnecessary work.

## Verification Signals

- Count retries per successful commit and observe tail latency
  under contention.
- Verify that no successful pair removes the last active
  member.
- Ensure repeated attempts produce one durable effect.

### Reference

[PostgreSQL Serializable Transactions — technical documentation](https://www.postgresql.org/docs/current/transaction-iso.html)

## Anti-Patterns

- Retrying COMMIT alone.
- Sending notifications inside a transaction that can still be
  aborted.
