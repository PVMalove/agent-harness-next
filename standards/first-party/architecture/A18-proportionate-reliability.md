---
id: A18
title: Proportionate Reliability
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A49]
---
# Proportionate Reliability

## Scope

A component can lose availability or data.

## Normative Rules

1. Classify the impact of loss, delay and duplication.
2. Select a recovery mechanism and name its owner before adding redundancy.

## Boundary Constraints

A suggestion panel may degrade to an empty view. A payment must retain its durable outcome.

## Example

```yaml
recommendations:
  timeout_ms: 80
  on_timeout: omit_panel
payment:
  on_timeout: reconcile_by_request_id
```

## Trade-offs

Replicas improve availability but add failover and consistency work.

## Verification Signals

Stop the optional recommendation service. Verify that checkout meets its deadline and exposes degradation.

## Anti-Patterns

Giving a transient notification the same recovery plan as a ledger.
