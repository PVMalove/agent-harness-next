---
id: KO03
title: Kubernetes Pod Disruption Budgets
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [kubernetes]
tier: production
maturity: theory-only
evidence: []
related: [DO03, KO04]
---
# Kubernetes Pod Disruption Budgets

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Limit voluntary disruption of replicated
Kubernetes services during node
maintenance.

### Related mechanisms

- [DO03 · Kubernetes Rolling Capacity and Rollback](../DO03-kubernetes-rolling-capacity-and-rollback.md)
- [KO04 · Kubernetes Resource Requests and CPU Throttling](KO04-resource-requests-and-cpu-throttling.md)

## Normative Rules

- Match the selector to the intended
  controller.
- Choose one availability constraint.
- Confirm spare placement capacity before
  eviction.

## Boundary Constraints

A budget governs voluntary evictions
through the eviction API.

It cannot prevent node failure or control a
workload controller's rolling upgrade
policy.

## Example

```yaml
apiVersion: policy/v1
kind: PodDisruptionBudget
metadata: {name: api}
spec:
  minAvailable: 2
  selector: {matchLabels: {app: api}}
```

With three ready replicas, inspect
disruptionsAllowed before draining one test
node.

Wait for the replacement to become ready
before the next eviction.

### Decision table

| Observation | Action |
| --- | --- |
| No disruptions allowed | Restore readiness or add capacity |
| Pod disappears despite budget | Identify eviction versus involuntary loss |

### Operational response

If draining stalls, compare desired health,
pod conditions and scheduling events.

Restore capacity before revising the
availability target.

## Trade-offs

Tight budgets preserve serving capacity but
can delay maintenance indefinitely on a
full cluster.

## Verification Signals

Test one unavailable replica before
starting maintenance.

Check the next unsafe eviction is rejected.

### Technical reference

[Kubernetes Pod Disruption Budgets — kubernetes.io](https://kubernetes.io/docs/tasks/run-application/configure-pdb/)

## Anti-Patterns

Assuming a direct pod deletion respects the
budget.
