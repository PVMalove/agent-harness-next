---
id: OT01
title: OpenTelemetry Context Propagation Across Queues
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [opentelemetry]
tier: production
maturity: theory-only
evidence: []
related: [A10, OB02]
---
# OpenTelemetry Context Propagation Across Queues

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Preserve causal relationships when a broker
separates publishers from asynchronous
handlers.

### Related mechanisms

- [A10 · Outbox, Inbox and Idempotency](../../A10-outbox-inbox-idempotency.md)
- [OB02 · Trace Sampling and Distributed Collector Routing](../OB02-trace-sampling-and-distributed-collector-routing.md)

## Normative Rules

- Inject the active context into message
  headers at publish time.
- Extract from each received message.
- Limit the active scope to one processing
  attempt.

## Boundary Constraints

A batch can contain several unrelated
parents.

Use links for multiple causal inputs.

Treat external baggage as untrusted metadata.

## Example

```text
publish: inject current context into headers
consume: extract context from headers
process: attach span, handle message, detach in finally
```

Publish two jobs from independent traces.

Deliver both on one worker and retry the
first after a failure.

Record attempt identity separately from the
business key.

### Decision table

| Observation | Action |
| --- | --- |
| One causal input | Continue the trusted context |
| Several independent parents | Use span links |

### Operational response

Compare the carrier before and after
serialization.

Check header casing and supported
propagators.

Start a fresh trace for malformed context
under the boundary policy.

## Trade-offs

Propagation improves diagnosis but adds
metadata and can link data across trust
boundaries.

## Verification Signals

Inspect parent IDs or links for both jobs.

Confirm no prior context remains on the
reused worker after an exception.

### Technical reference

[OpenTelemetry Context Propagation Across Queues — opentelemetry.io](https://opentelemetry.io/docs/concepts/context-propagation/)

## Anti-Patterns

Using trace identity to authorize processing
or deduplicate a payment.
