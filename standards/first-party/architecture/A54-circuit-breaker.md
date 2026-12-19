---
id: A54
title: Circuit Breaker
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: production
maturity: reference
evidence:
  - repo: agent-harness-next
    path: issues/834
    kind: spec
related:
  - A45
---
# Circuit Breaker

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A45 · Resilience Patterns](A45-resilience-patterns.md)

Repeated failures consume the caller’s remaining capacity.

## Normative Rules

1. Keep breaker state per dependency and failure policy.
2. Configure the counted failures, threshold, cooldown and number of
   probes.
3. Measure time through an injectable clock.

## Boundary Constraints

Closed admits requests.
At the threshold open the circuit and reject immediately.
After cooldown transition under synchronization and reserve one probe.
Probe success closes and resets the count.
Failure restarts the cooldown.

## Example

```text
closed --failure threshold--> open
open --cooldown--> half-open
half-open --probe succeeds--> closed
half-open --probe fails--> open
```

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

### S42 · C# — Circuit Breaker .NET

Share breaker state across calls to the protected dependency.
Count classified failures over a sampling window with minimum
throughput.
Limit half-open probes and release the probe slot on every outcome.

### P38 · Python — Circuit Breaker

For a proposed Python breaker, keep a separate state machine per
dependency.
Count eligible failures, use monotonic time and serialize state changes.
Reserve one probe after cooldown.
Run IO outside the state lock and release a canceled reservation.

### A45 · Resilience Patterns

Use capped exponential delay with full jitter.
Honor a retry hint only within the caller's remaining time.
A breaker rejects calls during an outage while a bulkhead limits
concurrent load.
Do not count validation failures as dependency outages.

Simulate a timeout after remote acceptance, a 429, a sustained 503 and
caller cancellation.
Observe the total elapsed time, number of sends and deduplicated
effects.

## Trade-offs

A long cooldown reduces pressure but delays detection of recovery.

## Verification Signals

Race callers at the expiry boundary.
Count real downstream attempts and rejected calls.
Ensure cancellation cannot leave a permanent half-open reservation.

[Catalog evidence, A54](https://github.com/PVMalove/agent-harness-next/issues/834)
Check how a half-open probe owns admission and releases it after failure.

## Anti-Patterns

Letting every waiting caller probe at once.
