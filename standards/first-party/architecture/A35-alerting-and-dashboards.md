---
id: A35
title: Alerting and Dashboards
audience: [architect, code-review]
languages: [any]
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A48]
---
# Alerting and Dashboards

## Scope

An operator must detect and diagnose service degradation.

## Normative Rules

1. Alert on sustained unavailability, error rate, lag and exhausted pools.
2. Include an owner, duration and runbook for each page.

## Boundary Constraints

Share host restart and SQL health rules at platform level. Services own queue age, dead letters and business targets.

## Example

```yaml
alert: OrdersOutboxDelayed
expr: max(orders_outbox_oldest_seconds) > 120
for: 5m
labels: {team: orders}
annotations: {runbook: "runbooks/orders-relay"}
```

## Trade-offs

Long windows suppress noise but delay detection. Pair fast and slow burn signals.

## Verification Signals

Inject a stuck consumer and check that the dashboard shows age, backlog and throughput before the page clears.

## Anti-Patterns

Paging on every isolated retry.
