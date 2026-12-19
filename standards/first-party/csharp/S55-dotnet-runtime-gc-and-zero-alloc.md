---
id: S55
title: C# — .NET Garbage Collection and Allocation Costs
audience:
  - developer
  - code-review
languages:
  - csharp
technologies: []
tier: highload
maturity: reference
evidence:
  - repo: agent-harness-next
    path: standards/first-party/csharp/references/S55.cs.txt
    kind: code
implements:
  - A72
  - A73
related:
  - C06
---
# C# — .NET Garbage Collection and Allocation Costs

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A72 · Capacity Estimation and Sizing](../architecture/A72-capacity-estimation-and-sizing.md)
- [A73 · Runtime Profiling and Diagnostics](../architecture/A73-runtime-profiling-and-diagnostics.md)
- [S13 · Structured Logging with Serilog](S13-logging-serilog.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

A .NET service approaches CPU or memory limits.

## Implementation Rules

1. Measure allocation rate, pause duration and live heap under the
   deployed CPU and memory limits.
2. Compare GC modes for the actual process role.
3. Optimize measured hot paths and preserve buffer ownership.

4. Compare Server GC with DATAS against a fixed workload and memory limit.
   Record heap size, pause time and throughput before changing GC settings.
   A 0x4B heap percentage means 75 percent. Reserve native memory too.
5. Use LoggerMessage for hot paths and a TagList with bounded dimensions.
   Set Microsoft.EntityFrameworkCore.Database.Command to Warning
   when full command logging adds measurable overhead.
6. Inspect dotnet-counters first and capture dotnet-trace for hot stacks.

## Good Example

A short migrator and a busy API have different lifetimes.
Compare peak working set and completion time for the job separately from
sustained API throughput and tail latency.

[View C# example for S55](references/S55.cs.txt)

### Slow requests with low CPU

#### Arrange

Capture request rate, queue duration, pool waits and thread or task
stacks over the same interval.
Record runtime resource limits.

#### Exercise the boundary

Compare a slow interval with a healthy interval under the same traffic.
Look for repeated waits on one shared resource before tuning memory.

#### Inspect the outcome

Change only the suspected constraint and replay the workload.
Confirm that useful throughput improves without transferring the queue
to another dependency.

### A72 · Capacity Estimation and Sizing

Estimate storage from daily writes, bytes per record, indexes, retention
and replicas.
Include native buffers, thread stacks and telemetry queues beside the
managed heap.
Model a node failure and a rolling deployment overlap.

Reconcile the estimate with load-test observations.
Increase replicas to the HPA ceiling and check the database retains
operational headroom for probes, migrations and failover.

### A73 · Runtime Profiling and Diagnostics

Use a CPU profile for sustained computation, a heap comparison for
retained memory and thread stacks for blocking.
Check cpu.stat for throttling and memory.events for OOM evidence.
Exit 137 alone does not identify the cause.

Repeat the same load with one change.
Compare useful throughput, p99, GC pauses and queue depth.
Restrict access to captured dumps and remove them according to the
incident policy.

### Review against A72

Compute peak operations from user actions, fan-out and retry allowance.
Estimate mean concurrency from arrival rate and service time in
consistent units.
Budget database pools across all replicas and processes.

Conservative margins reduce overload risk but reserve idle resources.

## Anti-Pattern

Assuming an allocation-free path from source inspection or copying a
0x4B heap percentage without checking native headroom.

## Verification

Repeat a fixed workload with one runtime change.
Inspect retained objects after load subsides and check that pooled data
cannot leak across requests.
