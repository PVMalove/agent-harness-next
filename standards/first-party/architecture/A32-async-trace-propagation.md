---
id: A32
title: Async Trace Propagation
audience: [architect, code-review]
languages: [any]
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A32.py.txt
    kind: code
related: [A10]
---
# Async Trace Propagation

## Scope

A relay publishes a message after its initiating request has ended.

## Normative Rules

1. Persist traceparent and optional tracestate with the outbox event.
2. Restore the context before starting a publish span.

## Boundary Constraints

Inject the publish context into headers. Consumers must extract it per delivery and release it after processing.

## Example

[View Python example for A32](references/A32.py.txt)

## Trade-offs

Durable carriers preserve causality but add metadata. Use links for batches with multiple parents.

## Verification Signals

Restart the publisher between commit and delivery. Check the producer and consumer share the original trace.

## Anti-Patterns

Reusing the first message context for an entire worker loop.
