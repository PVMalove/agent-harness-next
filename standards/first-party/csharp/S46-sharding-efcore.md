---
id: S46
title: C# — Shard Routing with EF Core
audience:
  - developer
  - code-review
languages:
  - csharp
technologies: []
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S46.cs.txt
    kind: code
implements:
  - A58
related:
  - C06
---
# C# — Shard Routing with EF Core

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [T09 · UUIDv7 Encoding and Distributed Identifier Generation](../architecture/technologies/T09-uuidv7-encoding-and-distributed-identifier-generation.md)
- [DB02 · PostgreSQL Execution Plans under Skew](../architecture/databases/sql/DB02-postgresql-execution-plans-under-skew.md)
- [A58 · Sharding and Partitioning](../architecture/A58-sharding-and-partitioning.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

An EF Core repository routes product GUIDs through an ordered shard map.

## Implementation Rules

1. Compute the stable 64-bit FNV-1a hash over the default byte
   representation written by Guid.TryWriteBytes.
2. Select an index modulo the ordered shard count.
3. Resolve the context from that map before starting the unit of
   work.

## Good Example

Changing map order moves keys even when shard count stays
constant.
Treat a map revision as a data migration.
Table partitions inside a shard are independent of the routing
calculation.

[View C# example for S46](references/S46.cs.txt)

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

A tenant map can route catalog requests.
Product ownership can use pinned IDs and a deterministic hash.
Compute all affected shards before taking locks.
Use an explicit coordinator or reject work that cannot run in one
shard.

Re-run routing vectors on independent processes.
Move one key under load, reject an old writer epoch and verify a
multi-key request cannot partially commit as a local transaction.

### Review against A58

Separate database partitioning from service-level sharding.
Choose the routing key from transaction locality.
Define a stable encoding, hash, map version and migration
procedure.

Locality accelerates common operations but complicates global
reporting and rebalancing.

### Regression check

Compare fixed vectors across processes.
Move a logical bucket and check stale writers cannot commit on the
former owner.

## Anti-Pattern

Assuming PostgreSQL native hash partitions use the same hash as
the application or routing with GetHashCode.

## Verification

Freeze GUID, byte sequence, map version and expected destination
in a compatibility fixture.
For `00112233-4455-6677-8899-aabbccddeeff`, expect
`0x4923210ea0d767e1` and index 0 in a three-shard map.
Compare old and new routers before accepting writes.
