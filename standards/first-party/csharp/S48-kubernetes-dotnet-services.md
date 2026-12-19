---
id: S48
title: C# — Kubernetes Deployment
audience:
  - developer
  - code-review
languages:
  - csharp
technologies:
  - kubernetes
  - helm
  - argocd
tier: production
maturity: reference
evidence:
  - repo: agent-harness-next
    path: standards/first-party/csharp/references/S48.cs.txt
    kind: code
implements:
  - A60
related:
  - C06
---
# C# — Kubernetes Deployment

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A60 · Container Orchestration with Kubernetes](../architecture/A60-container-orchestration-kubernetes.md)
- [DO02 · Canary Analysis and Release Decisions](../architecture/devops/DO02-canary-analysis-and-release-decisions.md)
- [DO03 · Kubernetes Rolling Capacity and Rollback](../architecture/devops/DO03-kubernetes-rolling-capacity-and-rollback.md)
- [KO03 · Kubernetes Pod Disruption Budgets](../architecture/devops/kubernetes/KO03-pod-disruption-budgets.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

A .NET host runs under Helm and Argo CD.

## Implementation Rules

1. Render independent workloads for API and background roles.
2. Run schema work through a migration job.
3. Match probes, resource requests and shutdown deadlines to each
   host.

4. Render a PodDisruptionBudget (PDB) for voluntary evictions.
   Check disruptionsAllowed before draining a node.
5. Test NetworkPolicy ingress and egress with an enforcing plugin.
   Allow required DNS and dependency traffic. Deny unrelated peers.
6. Measure the GC heap budget alongside native allocations.
   DOTNET_GCHeapHardLimitPercent=0x4B sets a 75 percent limit.
   Verify headroom under the deployed container memory limit.

## Good Example

A rollout temporarily runs old and new replicas together.
Include surge replicas in the database connection budget and
preserve compatibility with the previous image.

[View C# example for S48](references/S48.cs.txt)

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

Plan HPA maximum replicas against pool capacity.
Set resource requests, placement constraints, disruption budgets and
default-deny network policies with required egress.
Include preStop time in the termination budget.

Render production values and compare workloads with image targets.
Drain a node during rollout, stop a worker mid-job and check a
missing egress rule fails observably.

### Review against A60

Map each long-running host to a workload and each migration to a
one-shot PreSync job.
Define readiness, liveness and startup budgets separately.

Strict placement protects against node failure but can leave pods
pending.

### Regression check

Render the chart and drain a busy pod.
Check readiness, completed batches and cgroup peak memory during
replacement.

## Anti-Pattern

Setting a 30-second host timeout inside a 30-second pod grace period
that already spends 10 seconds in preStop.

## Verification

Render the production values and inspect secret mounts by role.
Interrupt migration and verify rollout ordering before testing
graceful termination.
