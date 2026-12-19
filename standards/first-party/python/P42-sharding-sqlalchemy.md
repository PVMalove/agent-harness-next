---
id: P42
title: Python — Shard Routing with SQLAlchemy
audience:
  - developer
  - code-review
languages:
  - python
technologies: []
tier: highload
maturity: theory-only
evidence: []
implements:
  - A58
related:
  - C06
---
# Python — Shard Routing with SQLAlchemy

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A58 · Sharding and Partitioning](../architecture/A58-sharding-and-partitioning.md)
- [P05 · Asynchronous SQLAlchemy Mapping](P05-sqlalchemy-orm.md)
- [P06 · Unit of Work with SQLAlchemy](P06-unit-of-work-sqlalchemy.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

PostgreSQL partitions or independent shards store tenant data.

This design has no verified implementation in the reference set.
Test it before adoption.

## Implementation Rules

1. Use PostgreSQL declarative partitioning inside one store when
   the goal is local maintenance.
2. For separate databases select an engine from a stable versioned
   ownership map before opening the session.
3. Reject or coordinate a mixed-shard command before its first
   mutation.

## Good Example

Keep the tenant-to-owner mapping independent of Python process
hashing.
Carry the expected map version into the write and reject stale
ownership after a move.
A single AsyncSession is not a distributed transaction
coordinator.

[View Python example for P42](references/P42.py.txt)

### Changing shard maps

#### Arrange

Freeze a representative key set and its current destination under
an ordered routing map.
Include keys near bucket boundaries.

#### Exercise the boundary

Compute the candidate map offline and group moving keys by old and
new owner.
Account for writes arriving during copying.

#### Inspect the outcome

Verify ownership and compare revisions before cutover.
Keep a recovery route for moved keys until old readers have
drained.

### A58 · Sharding and Partitioning

Resolve the SQLAlchemy engine before creating the
session. Bind the operation to one shard map version.
Reject a write whose keys resolve to independent
engines.

Change routing during a suspended request. Verify the
old owner rejects a stale write and no implicit second
transaction starts.

### Review against A58

Separate database partitioning from service-level sharding.
Choose the routing key from transaction locality.
Define a stable encoding, hash, map version and migration
procedure.

Locality accelerates common operations but complicates global
reporting and rebalancing.

## Anti-Pattern

Using Python hash() on a string to choose permanent shard
ownership.

## Verification

Run fixed keys with different hash seeds.
Reassign a tenant during a write and check the old owner rejects
it.
Confirm a multi-owner batch leaves all stores unchanged on
preflight failure.
