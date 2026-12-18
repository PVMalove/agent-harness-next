---
id: A06
title: Result and Errors
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A07]
---
# Result and Errors

## Scope

A caller must distinguish business rejection from infrastructure failure.

## Normative Rules

1. Represent expected rejection as a typed result with a stable code.
2. Propagate unexpected failures to the technical error boundary.

## Boundary Constraints

Transport adapters choose status codes. The domain owns rejection semantics.

## Example

```json
{"error":{"code":"stock_exhausted","retryable":false}}
```

## Trade-offs

Explicit outcomes require exhaustive mapping when a new rejection appears.

## Verification Signals

Compare an absent order with a database outage. Only the former returns order_not_found.

## Anti-Patterns

Catching all exceptions and returning an empty success.
