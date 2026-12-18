---
id: SD04
title: Regional Disaster Recovery and Write Fencing
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: []
tier: highload
maturity: theory-only
evidence: []
related:
  - A49
---
# Regional Disaster Recovery and Write Fencing

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [SD03 · Cell-Based Architecture and Failure Isolation](SD03-cell-based-architecture-and-failure-isolation.md)
- [DO04 · Terraform State Ownership and Interrupted Applies](../devops/DO04-terraform-state-ownership-and-interrupted-applies.md)

A stateful service needs a recovery site.
Choose backup and restore, a pilot light, warm standby
or active serving capacity from measured recovery
objectives and the ownership model.

See [A49 · Availability and Recovery](../A49-availability-and-recovery.md).

## Normative Rules

- The service owner must define acceptable data loss
  and elapsed recovery time for each state class.
- The operator must identify who can authorize
  promotion.
- Before enabling a new writer the system must exclude
  the old writer through a mechanism that remains
  effective during a partition.

## Boundary Constraints

Traffic routing is separate from write authority.
Cached DNS, background workers and existing connections
can continue using a former primary.
Account for databases, queues, object versions,
encryption keys and identity services when defining a
recoverable point.

## Example

```text
last acknowledged operation at 10:00:00 UTC
latest verified recoverable operation at 09:59:40 UTC
outage starts at 10:00, usable service returns at 10:12
observed gap = 20 seconds, elapsed recovery = 12 minutes
```

The gap describes this drill.
Check sequence numbers and affected business records
because timestamps alone can hide missing writes.
Include detection, decisions, restore, warmup and
validation in elapsed time.
Compare both observations with the approved objectives.

### Failure exercise

Isolate the primary region in a controlled exercise.
Keep an old worker connected to its original storage.
Promote only after proving the old writer cannot
commit.
Restore credentials and reconcile accepted but
unprocessed messages.

### Recovery and acceptance

Start with a bounded traffic fraction.
Validate read and write journeys and inspect
outstanding operations.
Before failback, replicate new writes to the recovered
site and repeat fencing in the opposite direction.
Preserve a record of unresolved losses.

## Trade-offs

A warm standby improves recovery time but consumes
steady capacity.
Asynchronous replication permits a loss window.
Active writes in multiple regions require explicit
conflict semantics beyond this single-writer procedure.

## Verification Signals

- Restore from an independent backup as well as testing
  regional promotion.
- Measure the last recoverable sequence, first
  successful transaction and duplicate external
  effects.
- Check that the recovery site sustains peak traffic
  after caches start cold.

### Technical reference

[Regional Disaster Recovery and Write Fencing — source documentation](https://docs.aws.amazon.com/wellarchitected/latest/reliability-pillar/rel_planning_for_recovery_disaster_recovery.html)

## Anti-Patterns

- Declaring recovery complete when infrastructure
  starts.
- Promoting a stale copy without fencing the previous
  writer or accounting for unfinished provider
  operations.
