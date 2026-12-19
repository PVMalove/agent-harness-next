---
id: A60
title: Container Orchestration with Kubernetes
audience:
  - architect
  - code-review
languages:
  - any
technologies:
  - kubernetes
tier: production
maturity: reference
evidence:
  - repo: agent-harness-next
    path: issues/834
    kind: spec
related:
  - A34
---
# Container Orchestration with Kubernetes

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A34 · Health and Readiness](A34-health-and-readiness.md)
- [DO03 · Kubernetes Rolling Capacity and Rollback](devops/DO03-kubernetes-rolling-capacity-and-rollback.md)
- [DO04 · Terraform State Ownership and Interrupted Applies](devops/DO04-terraform-state-ownership-and-interrupted-applies.md)
- [KO02 · Kubernetes Horizontal Pod Autoscaler Limits](devops/kubernetes/KO02-kubernetes-horizontal-pod-autoscaler-limits.md)

Kubernetes manages replicas and rollout order.

## Normative Rules

1. Map each long-running host to a workload and each migration to a
   one-shot PreSync job.
2. Define readiness, liveness and startup budgets separately.

## Boundary Constraints

Plan HPA maximum replicas against pool capacity.
Set resource requests, placement constraints, disruption budgets and
default-deny network policies with required egress.
Include preStop time in the termination budget.

## Example

```yaml
spec:
  minAvailable: 2
  selector:
    matchLabels: {app: orders}
```

### Termination during rollout

#### Arrange

Observe a ready pod with an active request and an in-flight delivery.
Start a rolling replacement under normal traffic.

#### Exercise the boundary

Trigger termination and record endpoint withdrawal, last accepted
request and worker shutdown.
Compare the total with the grace period.

#### Inspect the outcome

Admitted work completes or remains recoverable.
Inspect connection peaks while retiring and replacement pods overlap.

### S48 · C# — Kubernetes Deployment

Render independent workloads for API and background roles.
Run schema work through a migration job.
Match probes, resource requests and shutdown deadlines to each host.

### P44 · Python — Service Deployment on Kubernetes

Define separate API, migration and worker workloads.
Match probes to the actual FastAPI routes, set resource requests and
bound HPA maximum replicas by the shared pool budget.
Mount only the role's secrets.
Reserve termination time for preStop and resource cleanup.

### C15 · Container Hardening and Graceful Shutdown

Drop unused capabilities and run the production container as a non-root
user.
Mount explicit writable locations.
On termination stop intake, remove readiness, drain bounded work, flush
completed outcomes and release resources.
Count preStop time in the grace period.

## Trade-offs

Strict placement protects against node failure but can leave pods
pending.

## Verification Signals

Render production values and compare workloads with image targets.
Drain a node during rollout, stop a worker mid-job and check a missing
egress rule fails observably.

[Catalog evidence, A60](https://github.com/PVMalove/agent-harness-next/issues/834)
Check rendered ingress policy selectors against the actual service pods.

## Anti-Patterns

Scaling pods beyond the database connection budget.
