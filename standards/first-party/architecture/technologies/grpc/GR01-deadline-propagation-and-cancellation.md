---
id: GR01
title: gRPC Deadline Propagation and Cancellation
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [grpc]
tier: production
maturity: theory-only
evidence: []
related: [A40, T08]
---
# gRPC Deadline Propagation and Cancellation

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Bound downstream gRPC calls by the remaining
time on an incoming request.

### Related mechanisms

- [A40 · Synchronous Service Calls](../../A40-synchronous-service-calls.md)
- [T08 · gRPC Request Hedging and Attempt Budgets](../T08-grpc-request-hedging-and-attempt-budgets.md)

## Normative Rules

- Set a caller deadline.
- Propagate the remaining budget through
  supported client APIs.
- Reserve time for response construction and
  cleanup.

## Boundary Constraints

Cancellation is cooperative.

A server can finish an irreversible effect
before the caller observes DEADLINE_EXCEEDED.

Propagation defaults vary by runtime.

## Example

```text
incoming remaining: 180 ms
response reserve: 30 ms
dependency cap: 100 ms
child timeout: min(180 - 30, 100) ms
```

Recompute immediately before dispatch.

If no usable time remains, skip the child
call.

Pass cancellation to database and queue waits
that support it.

### Decision table

| Observation | Action |
| --- | --- |
| Budget exceeds cleanup reserve | Cap the child deadline |
| No useful time remains | Skip dispatch and release resources |

### Operational response

Trace deadline consumption per hop.

Separate time in the client queue from server
execution.

Reconcile uncertain writes using a durable
operation key.

## Trade-offs

Short budgets shed slow work early but can
waste completed work when return time is
underestimated.

## Verification Signals

Delay a dependency beyond the parent deadline.

Check the child observes cancellation and
releases its connection within the cleanup
budget.

### Technical reference

[gRPC Deadline Propagation and Cancellation — grpc.io](https://grpc.io/docs/guides/deadlines/)

## Anti-Patterns

Resetting a full timeout at each hop or retry.
