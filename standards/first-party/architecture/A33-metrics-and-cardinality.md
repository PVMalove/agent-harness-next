---
id: A33
title: Metrics and Cardinality
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A16]
---
# Metrics and Cardinality

## Scope

Metrics must remain affordable as traffic grows.

## Normative Rules

1. Measure rate, errors, duration and in-flight requests by route template and method.
2. Track pool pressure and query latency separately.

## Boundary Constraints

Allow only bounded dimensions. Put individual identifiers and SQL text outside metric labels.

## Example

```promql
sum by (route) (rate(http_requests_total{status=~"5.."}[5m]))
```

## Trade-offs

Coarse dimensions limit drill-down but keep series counts predictable.

## Verification Signals

Send requests for 10000 distinct IDs on the same route. Series count must remain stable.

## Anti-Patterns

Labeling a histogram with the full URL.
