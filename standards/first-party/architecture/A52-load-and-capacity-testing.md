---
id: A52
title: Load and Capacity Testing
audience: [architect, code-review]
languages: [any]
technologies: []
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A48]
---
# Load and Capacity Testing

## Scope

Release approval depends on capacity under realistic demand.

## Normative Rules

1. Model arrival rate, data distribution, authentication and request mix.
2. Set error, p95 and p99 thresholds from the SLO before the run.

## Boundary Constraints

Separate warm-up and measurement. Record dropped iterations and load-generator saturation alongside server metrics.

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

## Trade-offs

Open arrival models expose queue growth but need spare generator capacity.

## Verification Signals

Run a baseline and a burst. Require a failing release check when latency breaches its threshold despite zero HTTP errors.

## Anti-Patterns

Reporting only mean response time from a warm single-user run.
