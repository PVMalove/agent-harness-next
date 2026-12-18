---
id: A60
title: Container Orchestration with Kubernetes
audience: [architect, code-review]
languages: [any]
technologies: [kubernetes]
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A34]
---
# Container Orchestration with Kubernetes

## Scope

Kubernetes manages replicas and rollout order.

## Normative Rules

1. Set resource requests, startup and readiness probes, and a shutdown budget.
2. Apply migrations in a serialized PreSync job.

## Boundary Constraints

Use NetworkPolicy for traffic boundaries. Coordinate HPA limits, topology spread and a disruption budget with available capacity.

## Example

```yaml
spec:
  minAvailable: 2
  selector:
    matchLabels: {app: orders}
```

## Trade-offs

Strict placement protects against node failure but can leave pods pending.

## Verification Signals

Drain a node during rollout. Confirm that ready capacity stays sufficient and in-flight work finishes before termination.

## Anti-Patterns

Scaling pods beyond the database connection budget.
