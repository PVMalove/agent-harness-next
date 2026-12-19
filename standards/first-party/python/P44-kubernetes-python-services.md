---
id: P44
title: Python — Service Deployment on Kubernetes
audience:
  - developer
  - code-review
languages:
  - python
technologies:
  - kubernetes
tier: production
maturity: theory-only
evidence: []
implements:
  - A60
related:
  - C06
---
# Python — Service Deployment on Kubernetes

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A60 · Container Orchestration with Kubernetes](../architecture/A60-container-orchestration-kubernetes.md)
- [DO02 · Canary Analysis and Release Decisions](../architecture/devops/DO02-canary-analysis-and-release-decisions.md)
- [DO03 · Kubernetes Rolling Capacity and Rollback](../architecture/devops/DO03-kubernetes-rolling-capacity-and-rollback.md)
- [KO05 · Kubernetes Graceful Pod Termination](../architecture/devops/kubernetes/KO05-graceful-pod-termination.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

Kubernetes runs FastAPI hosts and asyncio workers.

This design has no verified implementation in the reference set.
Test it before adoption.

## Implementation Rules

1. Define separate API, migration and worker workloads.
2. Match probes to the actual FastAPI routes, set resource requests
   and bound HPA maximum replicas by the shared pool budget.
3. Mount only the role's secrets.
4. Reserve termination time for preStop and resource cleanup.

## Good Example

The API stops accepting traffic before drain.
On Linux a worker can bind SIGTERM to an asyncio event, stop
claiming jobs and finish a bounded prefix.
Run migrations once before rollout with an independent DDL identity.

[View Python example for P44](references/P44.py.txt)

### Termination during rollout

#### Arrange

Observe a ready pod with an active request and an in-flight
delivery.
Start a rolling replacement under normal traffic.

#### Exercise the boundary

Trigger termination and record endpoint withdrawal, last accepted
request and worker shutdown.
Compare the total with the grace period.

#### Inspect the outcome

Admitted work completes or remains recoverable.
Inspect connection peaks while retiring and replacement pods
overlap.

### A60 · Container Orchestration with Kubernetes

Route SIGTERM into the asyncio loop. Stop claiming work
before awaiting active tasks. Allocate the remaining
pod grace period between task drain and client
shutdown.

Terminate a busy test pod. Inspect the final claim and
confirm that another worker can recover it only after
expiry.

### Review against A60

Map each long-running host to a workload and each migration to a
one-shot PreSync job.
Define readiness, liveness and startup budgets separately.

Strict placement protects against node failure but can leave pods
pending.

### Regression check

Send SIGTERM to a busy Linux pod.
Check readiness falls before termination and unfinished work becomes
available for redelivery.

## Anti-Pattern

Making liveness depend on broker availability or giving a worker
longer to drain than the pod grace period.

## Verification

Terminate a pod during a lease.
Check readiness withdrawal, cleanup duration, recovery of
uncommitted work and survival of committed outcomes.
Render the chart with production values and inspect pool totals.
