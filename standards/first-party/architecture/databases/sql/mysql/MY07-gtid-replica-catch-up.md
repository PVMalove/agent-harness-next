---
id: MY07
title: MySQL GTID Replica Catch-Up
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [mysql]
tier: production
maturity: theory-only
evidence: []
related: [A47, MY05]
---
# MySQL GTID Replica Catch-Up

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Serve a dependent read on a replica only
after it has applied the required
transaction.

### Related mechanisms

- [A47 · Consistency Model](../../../A47-consistency-model.md)
- [MY05 · MySQL Online DDL and Metadata Locks](MY05-online-ddl-and-metadata-locks.md)

## Normative Rules

- Obtain the committed transaction GTID
  through session tracking.
- Pass a bounded wait to the same replica
  connection that will execute the read.
- Start a fresh snapshot after success.

## Boundary Constraints

The wait checks executed transaction
identifiers.

Replication filters or unrelated data
changes can invalidate assumptions about
row visibility.

## Example

```sql
SELECT WAIT_FOR_EXECUTED_GTID_SET(
 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee:42', 1
);
```

Replace the example identifier with the
write receipt.

A zero result means the set executed.

A result of one means timeout.

Handle errors separately from either
result.

### Decision table

| Observation | Action |
| --- | --- |
| Required set executed | Open a fresh read view |
| Wait exceeds its budget | Return a freshness error or use a bounded fallback |

### Operational response

Check replica applier errors and remaining
request time.

Route an eligible fallback to the primary
only within its concurrency budget.

## Trade-offs

Waiting preserves replica capacity for
fresh reads but adds tail latency during
lag.

## Verification Signals

Pause a lab applier.

Verify timeout, resume replay and confirm
the new value is visible in a new
transaction.

### Technical reference

[MySQL GTID Replica Catch-Up — dev.mysql.com](https://dev.mysql.com/doc/refman/8.4/en/gtid-functions.html)

## Anti-Patterns

Reading from a different pooled replica
after a successful wait.
