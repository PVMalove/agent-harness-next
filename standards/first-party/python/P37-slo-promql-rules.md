---
id: P37
title: Python — SLO PromQL Rules
audience:
  - developer
  - code-review
languages:
  - python
technologies: [prometheus]
tier: production
maturity: example
evidence:
  - repo: agent-harness-next
    path: standards/first-party/python/references/P37.py.txt
    kind: code
implements:
  - A48
  - A35
related:
  - C09
---
# Python — SLO PromQL Rules

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A35 · Alerting and Dashboards](../architecture/A35-alerting-and-dashboards.md)
- [A48 · Service-Level Objectives](../architecture/A48-service-level-objectives.md)
- [P14 · Service Tests with pytest](P14-testing-pytest.md)
- [MT01 · Prometheus Recording Rules](../architecture/observability/prometheus/MT01-prometheus-recording-rules.md)
- [MT02 · Prometheus Alert State and Label Identity](../architecture/observability/prometheus/MT02-prometheus-alert-state-and-label-identity.md)
- [C09 · Observability Checklist](../common/C09-observability-checklist.md)

A Prometheus rule evaluates a service objective.

## Implementation Rules

1. Define each alert from a named SLI and window.
2. Apply rate to each counter before summing.
3. For a classic latency histogram retain le and the service
   dimension before histogram_quantile.
4. Compute the error ratio from the same eligible population and
   window.

## Good Example

Keep common scrape and infrastructure failures in platform rules.
Put service projection lag and oldest outbox age in the service
rules.
Treat no traffic and a missing target differently from a measured
zero error rate.

[View Python example for P37](references/P37.py.txt)

### An error budget calculation

#### Arrange

For an illustrative request SLO of 99.9 percent, count 100000
eligible requests in one window.
The allowance is 100 bad requests.

#### Exercise the boundary

Classify 75 failed requests and determine whether slow responses
also count under this indicator.
Count an overlapping failure only once.

#### Inspect the outcome

With 75 distinct bad requests the remaining allowance is 25.
Reconcile the dashboard numerator and denominator against the same
population.

### A48 · Service-Level Objectives

For a search freshness promise, include projection delay and cache
lifetime.
Ten seconds of indexing lag followed by sixty seconds of cache life
can expose a seventy-second-old view.
State whether the limits are worst-case or measured percentiles.

Recompute the error budget with timeouts included.
Feed a fast and a slow breach to the alert rules and verify k6
measures the same operations.

### A35 · Alerting and Dashboards

Use traffic, failures, duration and saturation on the first
dashboard.
Link slow requests to traces and queue age to consumer throughput.
Detect a missing scrape separately from a healthy zero error count.

Simulate one failed scrape, a sustained error increase and an old
dead letter.
Confirm each condition has a distinct diagnosis and recovery signal.

## Anti-Pattern

Averaging instance percentiles or substituting a perfect success
rate for missing scrapes.

## Verification

Run promtool rule tests with a reset, empty population, one missing
instance and sustained lag.
Verify alert duration, ownership and dashboard expressions match the
exported metric names.
