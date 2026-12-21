---
id: AR01
title: Argo CD Sync Waves and Health Gates
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [argocd]
tier: production
maturity: theory-only
evidence: []
related: [DB10, HM01]
---
# Argo CD Sync Waves and Health Gates

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Sequence dependent Kubernetes resources during an
Argo CD application sync.

### Related mechanisms

- [DB10 · Expand and Contract Migrations](../../databases/DB10-expand-contract-migrations.md)
- [HM01 · Helm Values Precedence and Rendering](../helm/HM01-values-precedence-and-rendering.md)

## Normative Rules

- Place prerequisites in earlier waves of the
  appropriate phase.
- Define meaningful health checks.
- Make migration jobs safe to retry after ambiguous
  completion.

## Boundary Constraints

Phase precedes wave ordering.

A delay between waves cannot prove schema
readiness.

Selective sync can bypass hooks used by a full
deployment.

## Example

```yaml
metadata:
  annotations:
    argocd.argoproj.io/sync-wave: "-1"
```

Assign a compatible migration Job to wave minus one
and its Deployment to wave zero in the same Sync
phase.

Keep the old workload compatible with the expanded
schema.

### Decision table

| Observation | Action |
| --- | --- |
| Earlier wave unhealthy | Repair its readiness condition |
| Hook missing from a selective sync | Review the full sync procedure |

### Operational response

Inspect the earliest unhealthy resource and
migration receipt.

Repair the prerequisite before resuming sync.

Preserve evidence of failed jobs.

## Trade-offs

Explicit ordering reduces startup races but one
unhealthy dependency can block the rest of the
application.

## Verification Signals

Fail the migration on a disposable cluster.

Check the new deployment waits.

Retry and verify the migration effect occurs
exactly once.

### Technical reference

[Argo CD Sync Waves and Health Gates — argo-cd.readthedocs.io](https://argo-cd.readthedocs.io/en/stable/user-guide/sync-waves/)

## Anti-Patterns

Assuming an earlier wave in another independent
application imposes global order.
