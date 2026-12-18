---
id: A30
title: Structured Logging and Correlation
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A31]
---
# Structured Logging and Correlation

## Scope

Operators trace a request through logs from several processes.

## Normative Rules

1. Emit one JSON record per event with timestamp, level, logger, message, service and request ID.
2. Include active trace and span IDs.

## Boundary Constraints

Create correlation context at entry and clear it on exit. Exclude tokens and raw payloads.

## Example

```json
{"timestamp":"2026-01-01T12:00:00Z","level":"INFO","logger":"orders","service":"api","message":"accepted","request_id":"r7","trace_id":"3c42a01ff15340a585f41a138114fe42","span_id":"5ffae124125f052a"}
```

## Trade-offs

Structured fields increase storage but support precise incident queries.

## Verification Signals

Interleave requests A and B. Filter by A and check that no record contains B context.

## Anti-Patterns

Embedding the only correlation key in free text.
