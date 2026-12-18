---
id: A48
title: Service-Level Objectives
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related:
  - A35
---
# Service-Level Objectives

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [OB03 · Multiwindow SLO Burn Rate Alerts](observability/OB03-multiwindow-slo-burn-rate-alerts.md)
- [OB04 · Latency Histograms and Fleet Percentiles](observability/OB04-latency-histograms-and-fleet-percentiles.md)
- [A35 · Alerting and Dashboards](A35-alerting-and-dashboards.md)

A team defines reliability targets for a user journey.

- [OB03 · Multiwindow SLO Burn Rate Alerts](observability/OB03-multiwindow-slo-burn-rate-alerts.md)

## Normative Rules

1. Write an SLI as a ratio of good events to explicitly eligible events
   over a window.
2. Define its target, owner and exclusions.
3. Keep contractual penalties separate from internal objectives.

## Boundary Constraints

For a search freshness promise, include projection delay and cache
lifetime.
Ten seconds of indexing lag followed by sixty seconds of cache life can
expose a seventy-second-old view.
State whether the limits are worst-case or measured percentiles.

## Example

```promql
1 - sum(rate(http_requests_total{status=~"5.."}[5m]))
  / sum(rate(http_requests_total[5m]))
```

### An error budget calculation

#### Arrange

For an illustrative request SLO of 99.9 percent, count 100000 eligible
requests in one window.
The allowance is 100 bad requests.

#### Exercise the boundary

Classify 75 failed requests and determine whether slow responses also
count under this indicator.
Count an overlapping failure only once.

#### Inspect the outcome

With 75 distinct bad requests the remaining allowance is 25.
Reconcile the dashboard numerator and denominator against the same
population.

### P37 · Python — SLO PromQL Rules

Define each alert from a named SLI and window.
Apply rate to each counter before summing.
For a classic latency histogram retain le and the service dimension
before histogram_quantile.
Compute the error ratio from the same eligible population and window.

### C17 · k6 Load Test Recipe

Choose authenticated routes, expected response codes, user distribution,
warm-up and steady-state phases.
Set route-specific p95, p99 and failure thresholds.
Check the load generator can sustain the arrival rate and that the
gateway admits legitimate traffic.

### A35 · Alerting and Dashboards

Use traffic, failures, duration and saturation on the first dashboard.
Link slow requests to traces and queue age to consumer throughput.
Detect a missing scrape separately from a healthy zero error count.

Simulate one failed scrape, a sustained error increase and an old dead
letter.
Confirm each condition has a distinct diagnosis and recovery signal.

## Trade-offs

A tighter target reduces the error budget available for risky releases.

## Verification Signals

Recompute the error budget with timeouts included.
Feed a fast and a slow breach to the alert rules and verify k6 measures
the same operations.

## Anti-Patterns

Excluding timed-out requests from the denominator.
