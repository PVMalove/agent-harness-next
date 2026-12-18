---
id: C14
title: Production Rollout Checklist
audience: [architect, developer, code-review]
languages: [any]
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
implements: [A69, A27]
---
# Production Rollout Checklist

## Scope

A team promotes a release to production.

## Implementation Rules

1. Check rollback compatibility, migration ownership, separate DDL and DML credentials, ingress quotas and webhook authentication.
2. Gate promotion on probes and load results.

## Good Example

Run helm lint and render manifests. Apply expansion once, deploy a canary and run the k6 profile. Pause rollout on an SLO breach and restore the previous image.

```sh
set -eu
helm lint ./charts/orders
helm template orders ./charts/orders > rendered.yaml
k6 run tests/canary.js
```

## Anti-Pattern

Running a destructive migration before the canary can be evaluated.

## Verification

Rehearse rollback against the expanded schema. Record the digest, observed thresholds and person responsible for recovery.
