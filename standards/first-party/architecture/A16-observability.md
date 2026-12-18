---
id: A16
title: Observability
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A30]
---
# Observability

## Scope

A request spans multiple hosts.

## Normative Rules

1. Emit structured logs, duration and error metrics, and trace spans independently.
2. Correlate logs with traces by trace ID.

## Boundary Constraints

Telemetry export must use bounded buffers and cannot decide business success.

## Example

```json
{"service":"orders","event":"commit","trace_id":"3c42a01ff15340a585f41a138114fe42","duration_ms":17}
```

## Trade-offs

Sampling reduces cost but can omit rare failures. Keep aggregate counters independent.

## Verification Signals

Disable the collector and run a checkout. Confirm success and a visible export failure count.

## Anti-Patterns

Using a trace ID as a metric label.
