---
id: A48
title: Service-Level Objectives
audience: [architect, code-review]
languages: [any]
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A35]
---
# Service-Level Objectives

## Scope

A team defines reliability targets for a user journey.

## Normative Rules

1. Define the eligible population, good event, window and target.
2. Separate the measured SLI, internal SLO and contractual SLA.

## Boundary Constraints

Measure service rate, errors and duration. Track resource utilization, saturation and errors as diagnostic signals.

## Example

```promql
1 - sum(rate(http_requests_total{status=~"5.."}[5m]))
  / sum(rate(http_requests_total[5m]))
```

## Trade-offs

A tighter target reduces the error budget available for risky releases.

## Verification Signals

For 100000 eligible requests at 99.9% success, confirm a budget of 100 failures. Exercise the burn alert under load.

## Anti-Patterns

Excluding timed-out requests from the denominator.
