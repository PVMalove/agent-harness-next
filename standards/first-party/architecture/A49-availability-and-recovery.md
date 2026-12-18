---
id: A49
title: Availability and Recovery
audience:
  - architect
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
related:
  - A48
---
# Availability and Recovery

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A48 · Service-Level Objectives](A48-service-level-objectives.md)

A service needs a tested recovery plan.

- [SD04 · Regional Disaster Recovery and Write Fencing](system-design/SD04-regional-disaster-recovery-and-write-fencing.md)

## Normative Rules

1. Translate availability into a downtime allowance over a named period.
2. Set RTO and RPO per data class.
3. Select the minimum failure domains, recovery tooling and backups that
   meet those limits.

## Boundary Constraints

At 99.9% over thirty days a time-based SLO allows 43.2 minutes of
unavailability.
Include detection, promotion, routing and validation in recovery time.
A replica can copy a mistaken deletion immediately.

## Example

```yaml
orders:
  rpo_minutes: 5
  rto_minutes: 30
  exercise: restore_to_isolated_cluster
```

### Restoring after data loss

#### Arrange

Record the last acknowledged write and an independent timestamp before
isolating the primary.
Keep a recovery point available.

#### Exercise the boundary

Restore into an isolated environment and apply available logs.
Validate business records and dependent projections before enabling
writes.

#### Inspect the outcome

Measure the gap from the last acknowledged fact and elapsed time until
usable service.
Compare each measurement with its own recovery objective.

### C18 · Postmortem and RFC Template

Write the postmortem first.
Record UTC impact, detection, trigger, contributing conditions,
recovery, evidence and owned prevention actions.
Use a separate RFC for alternatives, constraints, costs, rollout gates
and rollback.
Link the accepted decision through A19.

### A48 · Service-Level Objectives

For a search freshness promise, include projection delay and cache
lifetime.
Ten seconds of indexing lag followed by sixty seconds of cache life can
expose a seventy-second-old view.
State whether the limits are worst-case or measured percentiles.

Recompute the error budget with timeouts included.
Feed a fast and a slow breach to the alert rules and verify k6 measures
the same operations.

## Trade-offs

Extra zones reduce correlated loss but increase cost and replication
latency.

## Verification Signals

Restore a backup at a recorded position, replay to the recovery point,
route a test request and compare both recovery time and missing events
with objectives.

## Anti-Patterns

Claiming four nines without checking the monthly downtime budget or
restore time.
