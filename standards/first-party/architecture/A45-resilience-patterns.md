---
id: A45
title: Resilience Patterns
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
    path: standards/first-party/architecture/references/A45.py.txt
    kind: code
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A45.cs.txt
    kind: code
related:
  - A54
---
# Resilience Patterns

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [T08 · gRPC Request Hedging and Attempt Budgets](technologies/T08-grpc-request-hedging-and-attempt-budgets.md)
- [SD01 · Admission Control and Tenant Fairness](system-design/SD01-admission-control-and-tenant-fairness.md)
- [A54 · Circuit Breaker](A54-circuit-breaker.md)

A dependency becomes slow or intermittently unavailable.

- [SD02 · Cascading Failure and Retry Amplification](system-design/SD02-cascading-failure-and-retry-amplification.md)

## Normative Rules

1. Allocate connect, per-attempt and total request budgets.
2. Identify the retry owner and which operations tolerate replay.
3. Count attempts made by the SDK as well as the application.

## Boundary Constraints

Use capped exponential delay with full jitter.
Honor a retry hint only within the caller's remaining time.
A breaker rejects calls during an outage while a bulkhead limits
concurrent load.
Do not count validation failures as dependency outages.

## Example

[Python](references/A45.py.txt) · [C#](references/A45.cs.txt)

### Retry multiplication

#### Arrange

Instrument attempts at the caller, gateway and downstream adapter.
Inject one transient failure at the destination.

#### Exercise the boundary

Enable retries in two layers temporarily in a test.
Count received calls and measure time left after backoff.

#### Inspect the outcome

Assign one retry owner and repeat.
Confirm the total fits the caller budget and that an unsafe write never
repeats on an ambiguous result.

### S38 · C# — HTTP Resilience and Retry Budgets

Configure resilience on a named or typed client.
Set an overall deadline and a shorter attempt timeout.
Exclude unsafe writes from automatic retries unless the receiver
enforces idempotency.

### P33 · Python — HTTPX Timeouts and Retries

Construct one HTTPX AsyncClient per dependency at startup.
Configure pool, connect, write and read deadlines within the use-case
budget.
Decide which RequestError cases can be retried and where the policy
runs.
Translate transport failures separately from HTTP business responses.

### P34 · Python — RabbitMQ Retry Ladder

Declare ordered retry queues with a queue TTL and dead-letter route back
to work.
Read queue names from x-death.
Choose the stage after the furthest known retry queue.
Ignore other queues and malformed entries.
Confirm replacement publication before ACK.
At exhaustion reject without requeue only when the final DLQ is
configured.

## Trade-offs

Retries hide short outages but multiply load during sustained failure.

## Verification Signals

Simulate a timeout after remote acceptance, a 429, a sustained 503 and
caller cancellation.
Observe the total elapsed time, number of sends and deduplicated
effects.

## Anti-Patterns

Retrying an ambiguous charge with a new payment key.
