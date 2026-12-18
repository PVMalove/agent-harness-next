---
id: A69
title: GitOps Deployment and CI/CD
audience: [architect, code-review]
languages: [any]
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A60]
---
# GitOps Deployment and CI/CD

## Scope

CI promotes a release to a reconciled environment.

## Normative Rules

1. Map each deployable group consistently across Compose, Helm and CI.
2. Promote immutable digests after tests and a k6 SLO gate.

## Boundary Constraints

Use Argo CD sync waves for dependencies. Keep secrets outside Git and make rollback a reviewed desired-state change.

## Example

```yaml
metadata:
  annotations:
    argocd.argoproj.io/hook: PreSync
    argocd.argoproj.io/sync-wave: "-1"
```

## Trade-offs

Reconciliation corrects drift but can undo emergency changes made only in the cluster.

## Verification Signals

Revert the deployment revision and verify image digest, readiness and schema compatibility.

## Anti-Patterns

Building a different image under the same tag during promotion.
