---
id: A40
title: Synchronous Service Calls
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: core
maturity: example
evidence:
  - repo: agent-harness-next
    path: standards/first-party/architecture/references/A40.py.txt
    kind: code
  - repo: agent-harness-next
    path: standards/first-party/architecture/references/A40.cs.txt
    kind: code
related:
  - A45
---
# Synchronous Service Calls

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A45 · Resilience Patterns](A45-resilience-patterns.md)
- [GR01 · gRPC Deadline Propagation and Cancellation](technologies/grpc/GR01-deadline-propagation-and-cancellation.md)

A remote response is necessary before a caller can finish.

## Normative Rules

1. Require a synchronous call only if its answer changes the
   current decision.
2. Give it an explicit schema, cancellation, timeout, error
   translation and one retry owner.

## Boundary Constraints

Batch the distinct product IDs of a checkout into one gRPC quote
request outside the database transaction.
Reject a missing required quote.
Omit optional enrichment only when the response contract permits
it.

## Example

[Python](references/A40.py.txt) · [C#](references/A40.cs.txt)

### Slow downstream call

#### Arrange

Assign an end-to-end deadline and record elapsed time before the
first dependency call.
Include connection setup in the measurement.

#### Exercise the boundary

Hold the remote response until the caller cancels.
Observe outstanding server work and connection usage after
cancellation.

#### Inspect the outcome

Propagate the remaining budget on every hop.
A later retry must not reset the original deadline or continue
after caller cancellation.

### S34 · C# — gRPC Between Services

Generate contracts from the versioned proto.
Reuse channels and propagate deadlines and cancellation.
Map structured status details to local errors at the adapter
boundary.

### A45 · Resilience Patterns

Use capped exponential delay with full jitter.
Honor a retry hint only within the caller's remaining time.
A breaker rejects calls during an outage while a bulkhead limits
concurrent load.
Do not count validation failures as dependency outages.

Simulate a timeout after remote acceptance, a 429, a sustained 503
and caller cancellation.
Observe the total elapsed time, number of sends and deduplicated
effects.

## Trade-offs

A synchronous answer simplifies sequencing but couples latency and
availability.

## Verification Signals

Compare a one-line cart with a large cart.
Require a bounded number of downstream calls and no open write
transaction while waiting.

## Anti-Patterns

Adding an unbounded chain of synchronous lookups to a list
endpoint.
