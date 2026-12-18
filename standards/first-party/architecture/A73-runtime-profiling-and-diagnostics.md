---
id: A73
title: Runtime Profiling and Diagnostics
audience: [architect, code-review]
languages: [any]
technologies: []
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A72]
---
# Runtime Profiling and Diagnostics

## Scope

Tail latency or memory use rises under a repeatable workload.

## Normative Rules

1. Capture a bounded CPU profile, allocation sample and runtime counters over the same interval.
2. Correlate pauses, runnable work and throttling.

## Boundary Constraints

Limit access to dumps and profile overhead. Confirm an OOM kill from cgroup events before attributing exit 137 to memory.

## Example

```sh
cat /sys/fs/cgroup/cpu.stat
cat /sys/fs/cgroup/memory.events
cat /sys/fs/cgroup/memory.current
```

## Trade-offs

Detailed captures help locate hot paths but can perturb production timing.

## Verification Signals

Repeat the same load after one fix. Compare flame graphs, queue depth, GC pauses and p99.

## Anti-Patterns

Increasing thread count without checking blocking calls and CPU quota.
