---
id: P36
title: Python — Locust Load Tests
audience:
  - developer
  - code-review
languages:
  - python
technologies: [locust]
tier: highload
maturity: theory-only
evidence: []
implements:
  - A52
related:
  - C06
---
# Python — Locust Load Tests

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A52 · Load and Capacity Testing](../architecture/A52-load-and-capacity-testing.md)
- [P14 · Service Tests with pytest](P14-testing-pytest.md)
- [P15 · Quality Gate](P15-quality-gate.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

Locust exercises a Python service under a defined SLO.

This design has no verified implementation in the reference set.
Test it before adoption.

## Implementation Rules

1. Use this Locust design only for an explicitly selected Python
   experiment.
2. Keep the k6 release gate in C17.
3. Model the request mix, credentials, wait time and stable route
   names.
4. Define failure and latency limits before starting the run.

## Good Example

A scenario with a fixed number of users measures a closed workload.
Record achieved requests per second and generator saturation.
Do not compare its raw iteration count to an open arrival model
without adjusting the workload.

[View Python example for P36](references/P36.py.txt)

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

Choose a Locust workload with explicit
user count and pacing. Record achieved
request rate separately from user count.
Check whether slow responses reduce
offered traffic.

Inject delay without changing the user
population. Compare completed requests and
latency before interpreting the
percentile.

### Review against A52

Select endpoint-level success and percentile thresholds before a run.
Record the build, data volume, offered arrival rate, warm-up interval,
credentials and client IP distribution.

Open arrival models expose queue growth but need spare generator
capacity.

### Regression check

Run headless with fixed users, spawn rate and duration.
Inject slow responses and verify CI fails even at zero transport
errors.

## Anti-Pattern

Treating an empty run as a successful performance test.

## Verification

After removing the delay, repeat the initial workload with the same user
count. Compare achieved request rate as well as p95. A closed workload can
issue fewer requests during an outage and hide saturation.

Run a healthy case, an empty case and an injected slow endpoint.
Check nonzero exit on missing observations or threshold failure.
Separate invalid credentials and quota responses from valid business
completions.
