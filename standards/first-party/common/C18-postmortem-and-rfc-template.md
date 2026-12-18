---
id: C18
title: Postmortem and RFC Template
audience: [architect, developer, code-review]
languages: [any]
technologies: []
tier: core
maturity: theory-only
evidence: []
implements: [A19, A49]
---
# Postmortem and RFC Template

## Scope

An incident leads to a proposed architecture change.

This design has no verified implementation in the reference set. Test it before adoption.

## Implementation Rules

1. Write a blameless postmortem with impact, UTC timeline, evidence, detection, recovery, contributing conditions and owned actions.
2. Write a separate RFC with options, costs, rollout and rollback.

## Good Example

A queue stalled for 12 minutes after a lease change. Record affected jobs and recovery timestamps. Compare shorter leases with renewal in the RFC. Assign a duplicate-delivery test to the relay owner with a due date.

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

## Anti-Pattern

Attributing the outage to one operator and closing the action as “be careful”.

## Verification

Reconstruct the timeline from evidence. Check every action has an owner and completion signal. Link the accepted choice to an ADR.
