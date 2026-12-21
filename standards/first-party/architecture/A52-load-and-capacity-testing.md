---
id: A52
title: Load and Capacity Testing
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: highload
maturity: reference
evidence:
  - repo: agent-harness-next
    path: issues/834
    kind: spec
related:
  - A48
---
# Load and Capacity Testing

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A48 · Service-Level Objectives](A48-service-level-objectives.md)
- [DO02 · Canary Analysis and Release Decisions](devops/DO02-canary-analysis-and-release-decisions.md)
- [SD01 · Admission Control and Tenant Fairness](system-design/SD01-admission-control-and-tenant-fairness.md)

Release approval depends on capacity under realistic demand.

## Normative Rules

1. Select endpoint-level success and percentile thresholds before a
   run.
2. Record the build, data volume, offered arrival rate, warm-up
   interval, credentials and client IP distribution.

## Boundary Constraints

Separate application saturation from edge rejection.
A single load generator without valid credentials can measure only 401
and 429 latency.
Validate expected business responses before interpreting latency
charts.

## Example

```javascript
export const options = {
  thresholds: {
    http_req_duration: ["p(95)<250", "p(99)<500"],
    http_req_failed: ["rate<0.01"],
    dropped_iterations: ["count==0"]
  }
}
```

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

### S40 · C# — Load Testing

Drive the deployed HTTP or gRPC entry point with representative
request mixes.
Record offered load and completed work together.
Correlate tail latency with runtime counters and pool waits.

### P36 · Python — Locust Load Tests

Use this Locust design only for an explicitly selected Python
experiment.
Keep the k6 release gate in C17.
Model the request mix, credentials, wait time and stable route names.
Define failure and latency limits before starting the run.

## Trade-offs

Open arrival models expose queue growth but need spare generator
capacity.

## Verification Signals

After the peak step, restore the baseline arrival rate. Record how long
queue depth, error rate and tail latency take to return to baseline. A
system that meets a short burst target but never drains cannot sustain
repeated bursts.

Include dropped iterations and counts by response class.
Break a threshold deliberately.
Confirm the release job fails and the report identifies which route
and workload caused it.

[Catalog evidence, A52](https://github.com/PVMalove/agent-harness-next/issues/834)
Compare k6 thresholds with the reported failure rate and p99 at the same offered load.

## Anti-Patterns

Reporting only mean response time from a warm single-user run.
