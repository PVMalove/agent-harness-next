---
id: P38
title: Python — Circuit Breaker
audience:
  - developer
  - code-review
languages:
  - python
technologies: []
tier: production
maturity: theory-only
evidence: []
implements:
  - A54
related:
  - C06
---
# Python — Circuit Breaker

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A54 · Circuit Breaker](../architecture/A54-circuit-breaker.md)
- [P35 · Cache-Aside with Redis](P35-redis-cache-aside.md)
- [P39 · Bulkheads with asyncio](P39-bulkhead-asyncio.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

A dependency client needs a circuit breaker.

This design has no verified implementation in the reference set.
Test it before adoption.

## Implementation Rules

1. For a proposed Python breaker, keep a separate state machine per
   dependency.
2. Count eligible failures, use monotonic time and serialize state
   changes.
3. Reserve one probe after cooldown.
4. Run IO outside the state lock and release a canceled reservation.

## Good Example

Model the client using a fake clock.
Define success, counted failure and caller cancellation as separate
inputs.
Record transitions and rejections by dependency name.
Do not pick a third-party library without an explicit compatibility
decision.

[View Python example for P38](references/P38.py.txt)

### A dependency recovering under load

#### Arrange

Warm the circuit above its minimum sample size.
Inject counted failures until the configured threshold opens it.

#### Exercise the boundary

Send parallel requests during cooldown and immediately after it.
Count actual network attempts separately from rejected admissions.

#### Inspect the outcome

Limit trial calls to the configured probe allowance.
A failed trial renews isolation and a successful trial restores traffic
according to policy.

### A54 · Circuit Breaker

Closed admits requests.
At the threshold open the circuit and reject immediately.
After cooldown transition under synchronization and reserve one probe.
Probe success closes and resets the count.
Failure restarts the cooldown.

Race callers at the expiry boundary.
Count real downstream attempts and rejected calls.
Ensure cancellation cannot leave a permanent half-open reservation.

### Review against A54

Keep breaker state per dependency and failure policy.
Configure the counted failures, threshold, cooldown and number of
probes.
Measure time through an injectable clock.

A long cooldown reduces pressure but delays detection of recovery.

### Regression check

Under a per-client lock, open after the configured failure threshold.
Advance a fake clock and race two admissions.
Only one probe may start.

## Anti-Pattern

Counting a caller cancellation as an outage or leaving a canceled probe
permanently active.

## Verification

Race two probe callers.
Cancel the winner and check recovery.
Simulate a delayed pre-open success and ensure it cannot close a newer
generation.
