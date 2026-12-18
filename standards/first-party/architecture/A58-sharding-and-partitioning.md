---
id: A58
title: Sharding and Partitioning
audience: [architect, code-review]
languages: [any]
technologies: []
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A68]
---
# Sharding and Partitioning

## Scope

One database no longer meets measured capacity targets.

## Normative Rules

1. Partition within a database for local maintenance.
2. For shards, choose a stable key and version the ownership map.

## Boundary Constraints

Fence the previous writer during moves. Detect cross-shard operations before opening a local transaction.

## Example

```sql
CREATE TABLE stock (tenant bigint, sku text, qty int, PRIMARY KEY (tenant, sku))
PARTITION BY HASH (tenant);
CREATE TABLE stock_0 PARTITION OF stock FOR VALUES WITH (MODULUS 2, REMAINDER 0);
CREATE TABLE stock_1 PARTITION OF stock FOR VALUES WITH (MODULUS 2, REMAINDER 1);
```

## Trade-offs

Locality accelerates common operations but complicates global reporting and rebalancing.

## Verification Signals

Move a tenant under concurrent writes. Verify that only the new owner accepts the next epoch.

## Anti-Patterns

Using a process-specific hash to route durable keys.
