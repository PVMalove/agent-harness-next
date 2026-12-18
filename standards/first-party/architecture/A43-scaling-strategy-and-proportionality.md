---
id: A43
title: Scaling Strategy and Proportionality
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related:
  - A72
---
# Scaling Strategy and Proportionality

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A72 · Capacity Estimation and Sizing](A72-capacity-estimation-and-sizing.md)

A team proposes a new scaling mechanism.

- [SD03 · Cell-Based Architecture and Failure Isolation](system-design/SD03-cell-based-architecture-and-failure-isolation.md)

## Normative Rules

1. Measure the workload at the target service level.
2. Identify whether CPU, storage, contention, network fan-out or a pool
   sets the first limit.
3. Record the simpler intervention attempted first.

## Boundary Constraints

Fix an unindexed filter or unbounded query before introducing a replica.
Use a projection for a different read shape.
Shard only when a single tuned store cannot satisfy the measured
requirement.

## Example

```text
Baseline: 350 requests/s, p99 480 ms, database CPU 91%
Target: p99 below 250 ms at 350 requests/s
First experiment: index the dominant query and repeat
```

### Finding the limiting resource

#### Arrange

Record completed requests, queue time, CPU and pool waits at a fixed
offered rate.
Keep the request mix unchanged.

#### Exercise the boundary

Add one application replica without increasing the database allowance.
Check whether work moves from an application queue to a connection
queue.

#### Inspect the outcome

Keep the change only if useful throughput or latency improves within the
resource budget.
Otherwise isolate the shared bottleneck.

### C11 · Performance Checklist

Write down page size, request mix, expected SQL and RPC counts and pool
limits.
Check the query plan, response compression and connection reuse.
Measure both common and worst supported inputs.
Keep waits and retries inside the end-to-end budget.

### C12 · Common Design Mistakes

Identify the measured constraint first.
Check whether a simpler indexed query, bounded batch or isolated worker
would address it.
For every added store or broker name the owner, recovery procedure and
trigger for removal.

### A72 · Capacity Estimation and Sizing

Estimate storage from daily writes, bytes per record, indexes, retention
and replicas.
Include native buffers, thread stacks and telemetry queues beside the
managed heap.
Model a node failure and a rolling deployment overlap.

Reconcile the estimate with load-test observations.
Increase replicas to the HPA ceiling and check the database retains
operational headroom for probes, migrations and failover.

## Trade-offs

Spare capacity absorbs bursts but costs money when idle.

## Verification Signals

Run the same dataset and arrival profile before and after the change.
Check p99, error rate, saturation, cost and recovery complexity
together.

## Anti-Patterns

Selecting shards solely from registered user count.
