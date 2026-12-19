---
id: A73
title: Runtime Profiling and Diagnostics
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
  - A72
---
# Runtime Profiling and Diagnostics

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A72 · Capacity Estimation and Sizing](A72-capacity-estimation-and-sizing.md)
- [DB03 · SQL Server Query Store and Plan Regression](databases/sql/DB03-sql-server-query-store-and-plan-regression.md)
- [OB04 · Latency Histograms and Fleet Percentiles](observability/OB04-latency-histograms-and-fleet-percentiles.md)

Tail latency or memory use rises under a repeatable workload.

## Normative Rules

1. Start with one reproducible symptom and a time window.
2. Record deployment digest, request mix, tail latency, CPU limits,
   queue depth, allocation rate and active connections.

## Boundary Constraints

Use a CPU profile for sustained computation, a heap comparison for
retained memory and thread stacks for blocking.
Check cpu.stat for throttling and memory.events for OOM evidence.
Exit 137 alone does not identify the cause.

## Example

```sh
cat /sys/fs/cgroup/cpu.stat
cat /sys/fs/cgroup/memory.events
cat /sys/fs/cgroup/memory.current
```

### Slow requests with low CPU

#### Arrange

Capture request rate, queue duration, pool waits and thread or task
stacks over the same interval.
Record runtime resource limits.

#### Exercise the boundary

Compare a slow interval with a healthy interval under the same
traffic.
Look for repeated waits on one shared resource before tuning memory.

#### Inspect the outcome

Change only the suspected constraint and replay the workload.
Confirm that useful throughput improves without transferring the
queue to another dependency.

### S55 · C# — .NET Garbage Collection and Allocation Costs

Measure allocation rate, pause duration and live heap under the
deployed CPU and memory limits.
Compare GC modes for the actual process role.
Optimize measured hot paths and preserve buffer ownership.

### A72 · Capacity Estimation and Sizing

Estimate storage from daily writes, bytes per record, indexes,
retention and replicas.
Include native buffers, thread stacks and telemetry queues beside
the managed heap.
Model a node failure and a rolling deployment overlap.

Reconcile the estimate with load-test observations.
Increase replicas to the HPA ceiling and check the database retains
operational headroom for probes, migrations and failover.

## Trade-offs

Detailed captures help locate hot paths but can perturb production
timing.

## Verification Signals

Repeat the same load with one change.
Compare useful throughput, p99, GC pauses and queue depth.
Restrict access to captured dumps and remove them according to the
incident policy.

[Catalog evidence, A73](https://github.com/PVMalove/agent-harness-next/issues/834)
Correlate CPU, heap and GC observations with the same latency interval.

## Anti-Patterns

Increasing thread count without checking blocking calls and CPU
quota.
