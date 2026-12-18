---
id: A18
title: Proportionate Reliability
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related:
  - A49
---
# Proportionate Reliability

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A49 · Availability and Recovery](A49-availability-and-recovery.md)

A component can lose availability or data.

## Normative Rules

1. For each dependency record what can be lost, the longest
   acceptable delay and the recovery owner.
2. Rank failure cost before selecting a queue, replica or fallback.

## Boundary Constraints

A search view can be rebuilt from committed data.
A session must fail closed if identity cannot be established.
An uncertain payment needs reconciliation using its original
identifier.

## Example

```yaml
recommendations:
  timeout_ms: 80
  on_timeout: omit_panel
payment:
  on_timeout: reconcile_by_request_id
```

### Choosing delivery guarantees

#### Arrange

Compare dropping an analytics notification with losing a payment
instruction.
Write down who detects each loss.

#### Exercise the boundary

Disable the receiver during a successful local commit.
Identify which facts can be regenerated and which require durable
delivery.

#### Inspect the outcome

Restore the receiver.
Demonstrate the recovery path and quantify unrecoverable effects
before choosing a retry or storage mechanism.

### C12 · Common Design Mistakes

Identify the measured constraint first.
Check whether a simpler indexed query, bounded batch or isolated
worker would address it.
For every added store or broker name the owner, recovery procedure
and trigger for removal.

### A49 · Availability and Recovery

At 99.9% over thirty days a time-based SLO allows 43.2 minutes of
unavailability.
Include detection, promotion, routing and validation in recovery
time.
A replica can copy a mistaken deletion immediately.

Restore a backup at a recorded position, replay to the recovery
point, route a test request and compare both recovery time and
missing events with objectives.

## Trade-offs

Replicas improve availability but add failover and consistency work.

## Verification Signals

Disable each dependency separately.
Verify which operations survive, what the user sees, what gets
retried and how operators detect unreconciled work.

## Anti-Patterns

Giving a transient notification the same recovery plan as a ledger.
