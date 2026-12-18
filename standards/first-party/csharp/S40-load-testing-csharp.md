---
id: S40
title: C# — Load Testing
audience:
  - developer
  - code-review
languages:
  - csharp
technologies:
  - k6
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S40.cs.txt
    kind: code
implements:
  - A52
related:
  - C06
---
# C# — Load Testing

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A52 · Load and Capacity Testing](../architecture/A52-load-and-capacity-testing.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [S14 · Service Tests with xUnit](S14-testing-xunit.md)
- [S15 · Quality Gate](S15-quality-gate.md)

A k6 run measures an ASP.NET Core release.

## Implementation Rules

1. Drive the deployed HTTP or gRPC entry point with representative
   request mixes.
2. Record offered load and completed work together.
3. Correlate tail latency with runtime counters and pool waits.

## Good Example

Run a warm baseline before increasing arrival rate.
Hold the first saturated step long enough to see whether queues drain
or keep growing.

[View C# example for S40](references/S40.cs.txt)

### Misleading latency improvement

#### Arrange

Establish a steady arrival rate and record achieved throughput
including failures.
Keep a histogram of all completed attempts.

#### Exercise the boundary

Increase arrivals past saturation and compare client timeouts with
server completions.
Inspect dropped iterations at the load generator.

#### Inspect the outcome

Report the first step that violates the objective.
A shorter successful-request percentile can hide a rising fraction of
abandoned work.

### A52 · Load and Capacity Testing

Separate application saturation from edge rejection.
A single load generator without valid credentials can measure only 401
and 429 latency.
Validate expected business responses before interpreting latency
charts.

Include dropped iterations and counts by response class.
Break a threshold deliberately.
Confirm the release job fails and the report identifies which route
and workload caused it.

### Review against A52

Select endpoint-level success and percentile thresholds before a run.
Record the build, data volume, offered arrival rate, warm-up interval,
credentials and client IP distribution.

Open arrival models expose queue growth but need spare generator
capacity.

### Regression check

Run C17 against the published build.
Align a p99 spike with queue depth and GC pause time before assigning
a cause.

## Anti-Pattern

Comparing a cold debug build to a warmed release or interpreting
rejected requests as throughput.

## Verification

Compare repeated runs on the same image and resource limits.
Reject a latency improvement that comes from dropping slow requests or
increasing error rates.
