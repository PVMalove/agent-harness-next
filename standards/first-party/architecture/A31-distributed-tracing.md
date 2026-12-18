---
id: A31
title: Distributed Tracing
audience: [architect, code-review]
languages: [any]
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A32]
---
# Distributed Tracing

## Scope

An HTTP or RPC operation calls another service.

## Normative Rules

1. Assign a stable service name per host.
2. Extract W3C context and create server and client spans around actual work.

## Boundary Constraints

Inject the active child context on outbound calls. Reject malformed carriers and start a fresh trace.

## Example

```http
GET /orders/7 HTTP/1.1
Host: orders.internal
traceparent: 00-3c42a01ff15340a585f41a138114fe42-5ffae124125f052a-01
```

## Trade-offs

More spans improve attribution but increase export volume and sampling cost.

## Verification Signals

Follow one request through two services. Verify the downstream parent matches the outbound span.

## Anti-Patterns

Using a random service name for each request.
