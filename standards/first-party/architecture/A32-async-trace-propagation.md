---
id: A32
title: Async Trace Propagation
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A32.py.txt
    kind: code
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A32.cs.txt
    kind: code
related:
  - A10
---
# Async Trace Propagation

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A10 · Outbox, Inbox and Idempotency](A10-outbox-inbox-idempotency.md)

A relay publishes a message after its initiating request has ended.

## Normative Rules

1. Capture trace context at transaction staging time.
2. Persist only the allowed W3C carrier, not process objects or
   arbitrary request headers.

## Boundary Constraints

After restart the relay extracts the stored parent, starts a
producer span, injects its context and publishes.
The consumer extracts per delivery and restores the previous context
in a finally block.

## Example

[Python](references/A32.py.txt) · [C#](references/A32.cs.txt)

### Delayed outbox dispatch

#### Arrange

Persist two envelopes from different requests in one batch.
End both producer activities before starting the dispatcher.

#### Exercise the boundary

Process the envelopes in reverse order.
Replace the second trace header with invalid input and repeat the
run.

#### Inspect the outcome

The valid envelope retains its producer relationship.
The malformed envelope starts an independent activity without
inheriting the previous row's context.

### S27 · C# — Outbox Trace Context .NET

Capture propagation fields while the producer activity is current.
Commit those fields with the outbox record.
Extract them explicitly before creating the delivery activity.

### P29 · Python — Outbox Trace Context

Serialize only traceparent and optional tracestate when staging the
event.
Deserialize a fresh carrier for each row.
Extract context before opening publish_message with producer kind.
Inject the producer context into broker headers.
Open consume_message with consumer kind and release it after
processing.

### C09 · Observability Checklist

Give each host a stable service name and one JSON log sink.
Bind request, actor and W3C context where available.
Emit request or cycle duration, outcomes and outstanding work.
Record message age and retries independently of HTTP success.

## Trade-offs

Durable carriers preserve causality but add metadata.
Use links for batches with multiple parents.

## Verification Signals

Trace two consecutive messages on the same worker, one with no
parent.
Confirm that the second never inherits the first message's context.

## Anti-Patterns

Reusing the first message context for an entire worker loop.
