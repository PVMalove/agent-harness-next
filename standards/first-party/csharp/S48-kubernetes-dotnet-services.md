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
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S48.cs.txt
    kind: code
implements:
  - A60
related:
  - C06
---
# C# — Kubernetes Deployment

## Scope

A .NET host runs under Helm and Argo CD.

## Implementation Rules

1. Render independent workloads for API and background roles.
2. Run schema work through a migration job.
3. Match probes, resource requests and shutdown deadlines to each
   host.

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
