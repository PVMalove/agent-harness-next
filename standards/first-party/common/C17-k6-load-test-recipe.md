---
id: C17
title: k6 Load Test Recipe
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies:
  - k6
tier: highload
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
implements:
  - A52
  - A48
---
# k6 Load Test Recipe

## Scope

[N01 · System Design Reading Map](../architecture/navigation/N01-reading-map.md)

- [OB03 · Multiwindow SLO Burn Rate Alerts](../architecture/observability/OB03-multiwindow-slo-burn-rate-alerts.md) · [OB04 · Latency Histograms and Fleet Percentiles](../architecture/observability/OB04-latency-histograms-and-fleet-percentiles.md)
- [A52 · Load and Capacity Testing](../architecture/A52-load-and-capacity-testing.md) · [A48 · Service-Level Objectives](../architecture/A48-service-level-objectives.md)

A release uses Grafana k6 to gate a user journey.

## Implementation Rules

1. Choose authenticated routes, expected response codes, user
   distribution, warm-up and steady-state phases.
2. Set route-specific p95, p99 and failure thresholds.
3. Check the load generator can sustain the arrival rate and that the
   gateway admits legitimate traffic.

## Good Example

For an illustrative read SLO, set http_req_duration thresholds to
p(95)<250 and p(99)<500 in milliseconds.
Refresh test JWTs and report quota rejections separately.

```javascript
import http from "k6/http"
export const options = {
  vus: 5, duration: "1m",
  thresholds: {http_req_duration: ["p(95)<250", "p(99)<500"],
               http_req_failed: ["rate<0.01"]}
}
export default function () {
  http.get(__ENV.BASE_URL + "/orders", {
    headers: {Authorization: "Bearer " + __ENV.TEST_TOKEN}
  })
}
```

### Misleading latency improvement

#### Arrange

Establish a steady arrival rate and record achieved throughput including
failures.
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
Validate expected business responses before interpreting latency charts.

Include dropped iterations and counts by response class.
Break a threshold deliberately.
Confirm the release job fails and the report identifies which route and
workload caused it.

### A48 · Service-Level Objectives

For a search freshness promise, include projection delay and cache
lifetime.
Ten seconds of indexing lag followed by sixty seconds of cache life can
expose a seventy-second-old view.
State whether the limits are worst-case or measured percentiles.

Recompute the error budget with timeouts included.
Feed a fast and a slow breach to the alert rules and verify k6 measures
the same operations.

## Anti-Pattern

Counting every 429 as a successful fast read or reporting only aggregate
throughput.

## Verification

Repeat the initial workload after the stress phase. Report recovery time
together with peak throughput. Keep failed checks and dropped iterations in
the result even if later samples succeed.

Attach the build, scenario, arrival rate, dropped iterations, success
count, 401 and 429 counts and resource charts.
A fast response consisting of authorization failures cannot establish
capacity.
