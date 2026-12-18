---
id: S34
title: C# — gRPC Between Services
audience:
  - developer
  - code-review
languages:
  - csharp
technologies:
  - grpc
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S34.cs.txt
    kind: code
implements:
  - A40
related:
  - C06
---
# C# — gRPC Between Services

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [T08 · gRPC Request Hedging and Attempt Budgets](../architecture/technologies/T08-grpc-request-hedging-and-attempt-budgets.md)
- [S38 · HTTP Resilience and Retry Budgets](S38-resilience-http-resilience.md)
- [A40 · Synchronous Service Calls](../architecture/A40-synchronous-service-calls.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

A .NET service calls another through gRPC.

## Implementation Rules

1. Generate contracts from the versioned proto.
2. Reuse channels and propagate deadlines and cancellation.
3. Map structured status details to local errors at the adapter
   boundary.

## Good Example

A downstream validation response carries a stable reason and field
details.
Handle an unfamiliar reason through a safe fallback while
preserving the transport status for diagnosis.

[View C# example for S34](references/S34.cs.txt)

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

### A40 · Synchronous Service Calls

Batch the distinct product IDs of a checkout into one gRPC quote
request outside the database transaction.
Reject a missing required quote.
Omit optional enrichment only when the response contract permits
it.

Compare a one-line cart with a large cart.
Require a bounded number of downstream calls and no open write
transaction while waiting.

### Review against A40

Require a synchronous call only if its answer changes the current
decision.
Give it an explicit schema, cancellation, timeout, error
translation and one retry owner.

A synchronous answer simplifies sequencing but couples latency and
availability.

### Regression check

Substitute the client at the port.
Simulate DeadlineExceeded, NotFound and cancellation and verify
different mappings.

## Anti-Pattern

Constructing a new channel per request or retrying a
non-idempotent RPC on every status.

## Verification

Run a client built from the previous schema against the new
server.
Test missing optional fields, an unknown reason and deadline
expiry.
