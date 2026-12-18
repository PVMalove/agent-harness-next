---
id: A43
title: Scaling Strategy and Proportionality
audience: [architect, code-review]
languages: [any]
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A72]
---
# Scaling Strategy and Proportionality

## Scope

A team proposes a new scaling mechanism.

## Normative Rules

1. Measure peak requests per second, data growth, p99 latency and saturation.
2. Identify the first exhausted resource before changing topology.

## Boundary Constraints

Set project thresholds from the workload and objectives. Require a simpler alternative and a rollback trigger.

## Example

```text
Baseline: 350 requests/s, p99 480 ms, database CPU 91%
Target: p99 below 250 ms at 350 requests/s
First experiment: index the dominant query and repeat
```

## Trade-offs

Spare capacity absorbs bursts but costs money when idle.

## Verification Signals

Repeat a representative peak after one change. Compare throughput at the same error and latency targets.

## Anti-Patterns

Selecting shards solely from registered user count.
