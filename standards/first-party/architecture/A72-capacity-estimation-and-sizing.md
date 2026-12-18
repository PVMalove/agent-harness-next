---
id: A72
title: Capacity Estimation and Sizing
audience: [architect, code-review]
languages: [any]
technologies: []
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A72.py.txt
    kind: code
related: [A43]
---
# Capacity Estimation and Sizing

## Scope

A workload needs a first capacity estimate.

## Normative Rules

1. Estimate peak rate, service time, bytes per request and retention.
2. Include fan-out, replication and operating headroom.

## Boundary Constraints

Check total pool connections across replicas and account for native memory inside cgroup limits.

## Example

[View Python example for A72](references/A72.py.txt)

## Trade-offs

Conservative margins reduce overload risk but reserve idle resources.

## Verification Signals

At 200 requests per second and 0.1 seconds mean service time, expect about 20 concurrent requests in steady state. Compare with a load run.

## Anti-Patterns

Sizing from daily averages without burst or failure headroom.
