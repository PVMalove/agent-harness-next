---
id: A72
title: Capacity Estimation and Sizing
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A72.py.txt
    kind: code
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A72.cs.txt
    kind: code
related:
  - A43
---
# Capacity Estimation and Sizing

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [CA01 · Redis Eviction and Origin Capacity](cache/CA01-redis-eviction-and-origin-capacity.md)
- [DO03 · Kubernetes Rolling Capacity and Rollback](devops/DO03-kubernetes-rolling-capacity-and-rollback.md)
- [SD01 · Admission Control and Tenant Fairness](system-design/SD01-admission-control-and-tenant-fairness.md)
- [A43 · Scaling Strategy and Proportionality](A43-scaling-strategy-and-proportionality.md)

A workload needs a first capacity estimate.

## Normative Rules

1. Compute peak operations from user actions, fan-out and retry
   allowance.
2. Estimate mean concurrency from arrival rate and service time in
   consistent units.
3. Budget database pools across all replicas and processes.

## Boundary Constraints

Estimate storage from daily writes, bytes per record, indexes,
retention and replicas.
Include native buffers, thread stacks and telemetry queues beside
the managed heap.
Model a node failure and a rolling deployment overlap.

## Example

[Python](references/A72.py.txt) · [C#](references/A72.cs.txt)

### Connection budget at rollout

#### Arrange

For an illustrative service with six replicas, two processes each
and ten connections per pool, reserve 120 application connections.

#### Exercise the boundary

Add two surge replicas with the same process model.
The new upper bound is 160 before migrations, monitoring or separate
pools.

#### Inspect the outcome

Compare the sum with usable database capacity after operational
reserves.
Recalculate whenever a role adds a data source or changes process
count.

### S55 · C# — .NET Garbage Collection and Allocation Costs

Measure allocation rate, pause duration and live heap under the
deployed CPU and memory limits.
Compare GC modes for the actual process role.
Optimize measured hot paths and preserve buffer ownership.

### A43 · Scaling Strategy and Proportionality

Fix an unindexed filter or unbounded query before introducing a
replica.
Use a projection for a different read shape.
Shard only when a single tuned store cannot satisfy the measured
requirement.

Run the same dataset and arrival profile before and after the
change.
Check p99, error rate, saturation, cost and recovery complexity
together.

## Trade-offs

Conservative margins reduce overload risk but reserve idle
resources.

## Verification Signals

Reconcile the estimate with load-test observations.
Increase replicas to the HPA ceiling and check the database retains
operational headroom for probes, migrations and failover.

## Anti-Patterns

Sizing from daily averages without burst or failure headroom.
