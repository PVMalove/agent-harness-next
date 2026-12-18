---
id: DO03
title: Kubernetes Rolling Capacity and Rollback
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: []
tier: highload
maturity: theory-only
evidence: []
related:
  - A60
---
# Kubernetes Rolling Capacity and Rollback

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [SD01 · Admission Control and Tenant Fairness](../system-design/SD01-admission-control-and-tenant-fairness.md)
- [DO02 · Canary Analysis and Release Decisions](DO02-canary-analysis-and-release-decisions.md)

A Deployment replaces long-running API replicas.
Budget the overlap between old, new and terminating
processes before changing rollout speed or
autoscaling limits.

See [A60 · Container Orchestration with Kubernetes](../A60-container-orchestration-kubernetes.md).

- [KO01 · Kubernetes Probe Configuration](kubernetes/KO01-kubernetes-probe-configuration.md)
- [KO02 · Kubernetes Horizontal Pod Autoscaler Limits](kubernetes/KO02-kubernetes-horizontal-pod-autoscaler-limits.md)

## Normative Rules

- The operator must specify readiness, minimum
  available capacity, surge allowance and a progress
  deadline.
- The workload must stop accepting work on
  termination and drain within the grace period.
- The delivery controller must decide what to do when
  progress stalls.

## Boundary Constraints

A progress deadline reports stalled progress.
It does not by itself guarantee rollback.
Terminating pods can retain connections and memory
after they leave the available replica count.
A disruption budget does not replace the Deployment
rollout strategy.

## Example

```text
desired replicas = 12, maxSurge = 3, maxUnavailable = 1
minimum available during normal rollout = 11
planned nonterminating overlap = 15 replicas
two additional draining pods x 20 connections = 40 extra slots
```

At twenty connections per pod the illustrative
overlap can consume 340 slots including the two
draining pods.
Add jobs and other roles separately.
Recalculate with the autoscaler maximum and actual
observed termination overlap before approving a
change.

### Failure exercise

Deploy a candidate that starts slowly and fails
readiness on one dependency.
Keep long requests active on retiring pods.
Observe available replicas, pending scheduling,
endpoint removal, memory and database connection
peaks.

### Recovery and acceptance

Pause further changes when capacity falls outside the
release envelope.
Restore a compatible previous template through the
authoritative deployment path.
Verify that the controller converges and that old
pods finish their work before reclaiming capacity.

## Trade-offs

More surge can shorten rollout if the cluster has
room.
With tight resource quotas it can leave pods pending.
A smaller unavailable allowance improves continuity
but can prevent progress during a dependency outage.

## Verification Signals

- Track ready and available counts against desired
  counts, termination duration and failed requests by
  revision.
- Check spare node capacity and connection headroom.
- Repeat with a failed image pull and verify an
  actionable rollout alert.

### Technical reference

[Kubernetes Rolling Capacity and Rollback — source documentation](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/)

## Anti-Patterns

- Relying on nominal replicas times pool size as the
  peak.
- Assuming the previous image can read every schema
  written by the candidate.
