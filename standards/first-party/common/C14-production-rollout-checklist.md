---
id: C14
title: Production Rollout Checklist
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
implements:
  - A69
  - A27
---
# Production Rollout Checklist

## Scope

[N01 · System Design Reading Map](../architecture/navigation/N01-reading-map.md)

- [DO01 · Build Provenance and Artifact Promotion](../architecture/devops/DO01-build-provenance-and-artifact-promotion.md)
- [DO02 · Canary Analysis and Release Decisions](../architecture/devops/DO02-canary-analysis-and-release-decisions.md)
- [DO03 · Kubernetes Rolling Capacity and Rollback](../architecture/devops/DO03-kubernetes-rolling-capacity-and-rollback.md)
- [DO04 · Terraform State Ownership and Interrupted Applies](../architecture/devops/DO04-terraform-state-ownership-and-interrupted-applies.md)
- [A69 · GitOps Deployment and CI/CD](../architecture/A69-gitops-deployment-and-ci-cd.md)
- [A27 · Schema Migrations](../architecture/A27-schema-migrations.md)

Promote one service group to an environment running a compatible
previous release.

## Implementation Rules

1. Pin the tested digest.
2. Compare Docker targets, Helm workloads, network policy and CI jobs
   for every host.
3. Check separate DDL and DML identities, webhook secrets, active
   consumers and rate limits.
4. Run migration before the new replicas take traffic.

## Good Example

Run helm lint and render manifests.
Apply expansion once, deploy a canary and run the k6 profile.
Pause rollout on an SLO breach and restore the previous image.

```sh
set -eu
helm lint ./charts/orders
helm template orders ./charts/orders > rendered.yaml
k6 run tests/canary.js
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

### A69 · GitOps Deployment and CI/CD

Apply infrastructure and policy dependencies before service workloads.
Use Argo CD sync waves and a PreSync job for schema expansion.
Promote the new image only after rendering the chart and running the
release load profile.

Reconcile a clean environment, inspect all expected host roles and
verify a Git revert restores the previous compatible image without
reverting applied data.

### A27 · Schema Migrations

Run one migrator under separate DDL credentials.
Track applied revisions.
Keep operations such as PostgreSQL CREATE INDEX CONCURRENTLY outside a
transaction block and verify the index state after interruption.

Interrupt a backfill after a committed batch.
Restart it and compare old and new reads.
Verify runtime accounts cannot run the migration themselves.

## Anti-Pattern

Running a destructive migration before the canary can be evaluated.

## Verification

Capture the migration revision, chart render, probe responses,
authenticated k6 thresholds and rollback result.
Exercise a real worker job to detect idle or no-op bindings.
Stop promotion on any missing role.
