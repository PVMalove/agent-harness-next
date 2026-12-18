---
id: S42
title: C# — Circuit Breaker .NET
audience:
  - developer
  - code-review
languages:
  - csharp
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S42.cs.txt
    kind: code
implements:
  - A54
related:
  - C06
---
# C# — Circuit Breaker .NET

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A54 · Circuit Breaker](../architecture/A54-circuit-breaker.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [S22 · Telegram and External Clients](S22-telegram-and-external-clients.md)
- [S23 · S3 Object Storage](S23-object-storage-s3-client.md)

A .NET dependency fails repeatedly.

## Implementation Rules

1. Share breaker state across calls to the protected dependency.
2. Count classified failures over a sampling window with minimum
   throughput.
3. Limit half-open probes and release the probe slot on every
   outcome.

## Good Example

The example isolates probe admission after a trip.
The surrounding policy decides when to call Trip.
Only the admitted probe may report recovery for the current
opening.

[View C# example for S42](references/S42.cs.txt)

### A dependency recovering under load

#### Arrange

Warm the circuit above its minimum sample size.
Inject counted failures until the configured threshold opens it.

#### Exercise the boundary

Send parallel requests during cooldown and immediately after it.
Count actual network attempts separately from rejected admissions.

#### Inspect the outcome

Limit trial calls to the configured probe allowance.
A failed trial renews isolation and a successful trial restores
traffic according to policy.

### A54 · Circuit Breaker

Closed admits requests.
At the threshold open the circuit and reject immediately.
After cooldown transition under synchronization and reserve one
probe.
Probe success closes and resets the count.
Failure restarts the cooldown.

Race callers at the expiry boundary.
Count real downstream attempts and rejected calls.
Ensure cancellation cannot leave a permanent half-open
reservation.

### Review against A54

Keep breaker state per dependency and failure policy.
Configure the counted failures, threshold, cooldown and number of
probes.
Measure time through an injectable clock.

A long cooldown reduces pressure but delays detection of recovery.

### Regression check

Call Trip at the threshold.
Advance fake time and race 50 callers.
Only the active probe may recover or reopen the circuit.

## Anti-Pattern

Holding a lock across network IO or resetting the breaker from an
unrelated late success.

## Verification

Advance a fake clock to the cooldown boundary and race concurrent
callers.
Fail the probe and confirm a new cooldown before permitting
recovery.
