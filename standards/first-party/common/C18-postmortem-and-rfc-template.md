---
id: C18
title: Postmortem and RFC Template
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: []
tier: core
maturity: theory-only
evidence: []
implements:
  - A19
  - A49
---
# Postmortem and RFC Template

## Scope

[N01 · System Design Reading Map](../architecture/navigation/N01-reading-map.md)

- [A19 · Decision Records](../architecture/A19-decision-records.md)
- [A49 · Availability and Recovery](../architecture/A49-availability-and-recovery.md)

A production incident motivates a proposed design change.

This template is a proposal.
Validate it against a real incident before adoption.

## Implementation Rules

1. Write the postmortem first.
2. Record UTC impact, detection, trigger, contributing conditions,
   recovery, evidence and owned prevention actions.
3. Use a separate RFC for alternatives, constraints, costs, rollout
   gates and rollback.
4. Link the accepted decision through A19.

## Good Example

A queue stalled for 12 minutes after a lease change.
Record affected jobs and recovery timestamps.
Compare shorter leases with renewal in the RFC.
Assign a duplicate-delivery test to the relay owner with a due date.

```yaml
incident:
  impact: 84 delayed jobs
  start_utc: "2026-02-01T10:00:00Z"
  recovered_utc: "2026-02-01T10:12:00Z"
  action: {owner: relay, check: replay_test, due: "2026-02-08"}
rfc:
  options: [short_lease, lease_renewal]
  rollback: restore_previous_lease_duration
```

### Revisiting a decision

#### Arrange

Find the assumption that justified keeping a query on the primary.
Capture current peak latency and pool wait.

#### Exercise the boundary

Measure a replica candidate against the same traffic and the maximum
acceptable read delay.
Record consistency exceptions.

#### Inspect the outcome

Keep the original rationale visible.
If evidence justifies a change, link a superseding decision with the
rollout and reversal conditions.

### A19 · Decision Records

Include trigger, evidence, options, constraints, selected behavior,
rejected alternatives and consequences.
Record who accepts the decision and what observation requires
reconsideration.

Follow one requirement to its active ADR and implementation test.
Check a superseding record links back and the earlier decision remains
readable.

### A49 · Availability and Recovery

At 99.9% over thirty days a time-based SLO allows 43.2 minutes of
unavailability.
Include detection, promotion, routing and validation in recovery time.
A replica can copy a mistaken deletion immediately.

Restore a backup at a recorded position, replay to the recovery point,
route a test request and compare both recovery time and missing events
with objectives.

## Anti-Pattern

Attributing the outage to one operator and closing the action as “be
careful”.

## Verification

Check the timeline against dashboards and deployment events.
Give each action an owner, due date and observable completion condition.
Require an explicit unresolved-question list before accepting the RFC.
