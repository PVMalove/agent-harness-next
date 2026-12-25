---
id: DO04
title: Terraform State Ownership and Interrupted Applies
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: [terraform]
tier: highload
maturity: theory-only
evidence: []
related:
  - A69
---
# Terraform State Ownership and Interrupted Applies

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [A69 · GitOps Deployment and CI/CD](../A69-gitops-deployment-and-ci-cd.md)
- [DO01 · Build Provenance and Artifact Promotion](DO01-build-provenance-and-artifact-promotion.md)
- [SD04 · Regional Disaster Recovery and Write Fencing](../system-design/SD04-regional-disaster-recovery-and-write-fencing.md)

Multiple delivery jobs manage infrastructure through
shared Terraform state.
Prevent concurrent writers and recover safely when a
provider operation finishes after its pipeline
disappears.

## Normative Rules

- The platform owner must select a backend that supports
  locking for this workflow.
- Serialize applies by state identity across all
  pipelines.
- Restrict access to state and saved plans because both
  can contain sensitive values.
- Bind approval to the reviewed revision and plan.

## Boundary Constraints

A backend lock protects one state.
It cannot prevent another state from managing the same
remote object.
Assign each resource one owner.
A cancelled CI job does not prove that its process
stopped or that the provider abandoned an outstanding
request.

## Example

```text
state = production/network
job A holds lock L and requests a subnet
job B waits on the same state
job A disconnects before recording provider completion
```

Check the original runner, lock owner and provider
operation history.
Identify whether the remote subnet exists and whether
the current state records its identity.
Preserve the last known state version through the
secured backend before repair.

### Failure exercise

Interrupt a sandbox apply after resource creation.
Start a competing job with a bounded lock wait.
Confirm it cannot write while the original process
remains active.
Test the recovery path for an orphaned lock separately.

### Recovery and acceptance

Only a verified abandoned lock under the operator's
control is a candidate for force-unlock using its exact
ID.
Reconcile existing resources through the reviewed import
or recovery procedure.
Produce a fresh plan and inspect replacements before
resuming.

## Trade-offs

Large states serialize unrelated changes and increase
recovery scope.
Smaller states require explicit ownership and dependency
order.
Separate environments and independent lifecycles before
splitting tightly coupled resources.

## Verification Signals

- Verify the second job waited, the recovered plan
  recognizes the existing resource and no duplicate was
  created.
- Check that state snapshots and plans remain
  inaccessible to untrusted jobs.
- Rehearse a restore without writing to production.

### Technical reference

[Terraform State Ownership and Interrupted Applies — source documentation](https://developer.hashicorp.com/terraform/language/state/locking)

## Anti-Patterns

- Disabling locking to unblock a queue.
- Applying a stale plan after state repair or publishing
  sensitive plan output in a public build log.
