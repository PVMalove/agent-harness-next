---
id: A58
title: Sharding and Partitioning
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: highload
maturity: reference
evidence:
  - repo: agent-harness-next
    path: issues/834
    kind: spec
related:
  - A68
---
# Sharding and Partitioning

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A68 · Distributed Systems Invariants](A68-distributed-systems-invariants.md)
- [DB06 · DynamoDB Hot Keys and Write Distribution](databases/nosql/DB06-dynamodb-hot-keys-and-write-distribution.md)
- [PG10 · PostgreSQL Range Partitioning and Pruning](databases/sql/postgresql/PG10-postgresql-range-partitioning-and-pruning.md)
- [T03 · Cassandra Partition Keys and Clustering Order](technologies/T03-cassandra-partition-keys-and-clustering-order.md)
- [T09 · UUIDv7 Encoding and Distributed Identifier Generation](technologies/T09-uuidv7-encoding-and-distributed-identifier-generation.md)

One database no longer meets measured capacity targets.

## Normative Rules

1. Separate database partitioning from service-level sharding.
2. Choose the routing key from transaction locality.
3. Define a stable encoding, hash, map version and migration procedure.

## Boundary Constraints

A tenant map can route catalog requests.
Product ownership can use pinned IDs and a deterministic hash.
Compute all affected shards before taking locks.
Use an explicit coordinator or reject work that cannot run in one shard.

## Example

```sql
CREATE TABLE stock (tenant bigint, sku text, qty int, PRIMARY KEY (tenant, sku))
PARTITION BY HASH (tenant);
CREATE TABLE stock_0 PARTITION OF stock FOR VALUES WITH (MODULUS 2, REMAINDER 0);
CREATE TABLE stock_1 PARTITION OF stock FOR VALUES WITH (MODULUS 2, REMAINDER 1);
```

### Changing shard maps

#### Arrange

Freeze a representative key set and its current destination under an
ordered routing map.
Include keys near bucket boundaries.

#### Exercise the boundary

Compute the candidate map offline and group moving keys by old and new
owner.
Account for writes arriving during copying.

#### Inspect the outcome

Verify ownership and compare revisions before cutover.
Keep a recovery route for moved keys until old readers have drained.

### S46 · C# — Shard Routing with EF Core

Compute the stable 64-bit FNV-1a hash over the default byte
representation written by Guid.TryWriteBytes.
Select an index modulo the ordered shard count.
Resolve the context from that map before starting the unit of work.

### P42 · Python — Shard Routing with SQLAlchemy

Use PostgreSQL declarative partitioning inside one store when the goal
is local maintenance.
For separate databases select an engine from a stable versioned
ownership map before opening the session.
Reject or coordinate a mixed-shard command before its first mutation.

### A68 · Distributed Systems Invariants

Use a monotonic generation or revision for write ordering.
Wall time can measure expiry but cannot prove causality.
For quorum reads document replica count, read and write sets, conflict
handling and what a partition permits.

Resume a stale owner after a long pause and clock jump.
Reject its writes atomically and repeat during a map change.
Check the declared consistency cost with and without partition.

## Trade-offs

Locality accelerates common operations but complicates global reporting
and rebalancing.

## Verification Signals

Re-run routing vectors on independent processes.
Move one key under load, reject an old writer epoch and verify a
multi-key request cannot partially commit as a local transaction.

[Catalog evidence, A58](https://github.com/PVMalove/agent-harness-next/issues/834)
Trace one inventory key through shard selection and record the mapped owner.

## Anti-Patterns

Using a process-specific hash to route durable keys.
