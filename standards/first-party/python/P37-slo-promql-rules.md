---
id: P37
title: Python — SLO PromQL Rules
audience: [developer, code-review]
languages: [python]
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P37.py.txt
    kind: code
implements: [A48, A35]
related: [C09]
---
# Python — SLO PromQL Rules

## Scope

A Prometheus rule evaluates a service objective.

## Implementation Rules

1. Apply rate before aggregation and preserve le for histogram_quantile.
2. Use matching windows for the 5xx ratio.
3. Keep platform availability separate from service lag.

## Good Example

[View Python example for P37](references/P37.py.txt)

## Anti-Pattern

Averaging instance percentiles or substituting a perfect success rate for missing scrapes.

## Verification

Use promtool rule tests with a counter reset, zero traffic and a sustained lag breach. Verify each alert routes to its owner.
