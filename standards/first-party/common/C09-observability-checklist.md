---
id: C09
title: Observability Checklist
audience: [architect, developer, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
implements: [A16, A32, A33]
---
# Observability Checklist

## Scope

An endpoint, worker, consumer or relay enters service.

## Implementation Rules

1. Declare a stable service name.
2. Emit correlated JSON logs, bounded metrics and trace spans.
3. Count failures and duration even when processing aborts.

## Good Example

An HTTP request records route and status. Its relay exposes oldest pending age and attempts. A consumer logs trace_id and delivery outcome and tracks backlog. A worker reports last successful cycle.

```promql
sum by (service) (rate(delivery_failures_total[5m]))
max by (service) (outbox_oldest_pending_seconds)
```

## Anti-Pattern

A green process gauge conceals an outbox that has stopped draining.

## Verification

Follow one failed delivery across all hosts. Verify matching context, an error counter increment and no message ID labels.
