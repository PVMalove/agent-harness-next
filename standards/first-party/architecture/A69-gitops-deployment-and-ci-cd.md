---
id: A69
title: GitOps Deployment and CI/CD
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: production
maturity: reference
evidence:
  - repo: agent-harness-next
    path: issues/834
    kind: spec
related:
  - A60
---
# GitOps Deployment and CI/CD

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A60 · Container Orchestration with Kubernetes](A60-container-orchestration-kubernetes.md)
- [DO01 · Build Provenance and Artifact Promotion](devops/DO01-build-provenance-and-artifact-promotion.md)
- [DO02 · Canary Analysis and Release Decisions](devops/DO02-canary-analysis-and-release-decisions.md)
- [DO03 · Kubernetes Rolling Capacity and Rollback](devops/DO03-kubernetes-rolling-capacity-and-rollback.md)
- [DO04 · Terraform State Ownership and Interrupted Applies](devops/DO04-terraform-state-ownership-and-interrupted-applies.md)

CI promotes a release to a reconciled environment.

## Normative Rules

1. Use the same deployment group identity across Compose, Kubernetes
   namespaces, Helm releases and CI jobs.
2. Publish the exact image digest that passed tests.

## Boundary Constraints

Apply infrastructure and policy dependencies before service workloads.
Use Argo CD sync waves and a PreSync job for schema expansion.
Promote the new image only after rendering the chart and running the
release load profile.

## Example

```yaml
metadata:
  annotations:
    argocd.argoproj.io/hook: PreSync
    argocd.argoproj.io/sync-wave: "-1"
```

### Reverting a deployment

#### Arrange

Record the desired image digest, rendered configuration and live
revision.
Deploy a candidate through the normal reconciliation path.

#### Exercise the boundary

Fail readiness and revert the desired revision.
Observe how the controller treats a manual edit that conflicts with
declared state.

#### Inspect the outcome

Compare live digests and traffic after reconciliation.
Check schema compatibility separately because reverting an image cannot
undo persisted changes.

### C14 · Production Rollout Checklist

Pin the tested digest.
Compare Docker targets, Helm workloads, network policy and CI jobs for
every host.
Check separate DDL and DML identities, webhook secrets, active consumers
and rate limits.
Run migration before the new replicas take traffic.

### A60 · Container Orchestration with Kubernetes

Plan HPA maximum replicas against pool capacity.
Set resource requests, placement constraints, disruption budgets and
default-deny network policies with required egress.
Include preStop time in the termination budget.

Render production values and compare workloads with image targets.
Drain a node during rollout, stop a worker mid-job and check a missing
egress rule fails observably.

## Trade-offs

Reconciliation corrects drift but can undo emergency changes made only
in the cluster.

## Verification Signals

Reconcile a clean environment, inspect all expected host roles and
verify a Git revert restores the previous compatible image without
reverting applied data.

[Catalog evidence, A69](https://github.com/PVMalove/agent-harness-next/issues/834)
Compare the deployment application sync policy with its selected Helm revision.

## Anti-Patterns

Building a different image under the same tag during promotion.
