---
id: P33
title: Python — HTTPX Timeouts and Retries
audience:
  - developer
  - code-review
languages:
  - python
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P33.py.txt
    kind: code
implements:
  - A45
related:
  - C06
---
# Python — HTTPX Timeouts and Retries

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A45 · Resilience Patterns](../architecture/A45-resilience-patterns.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [P22 · Telegram Updates with aiogram](P22-telegram-aiogram.md)
- [P23 · S3 Object Storage](P23-object-storage-s3-client.md)

An HTTPX adapter calls a remote endpoint.

## Implementation Rules

1. Construct one HTTPX AsyncClient per dependency at startup.
2. Configure pool, connect, write and read deadlines within the
   use-case budget.
3. Decide which RequestError cases can be retried and where the policy
   runs.
4. Translate transport failures separately from HTTP business
   responses.

## Good Example

For a safe lookup, a connect timeout can use a bounded jittered retry.
A rejected request is not a successful empty result.
Avoid replaying a write after an unknown response unless the provider
honors the original idempotency key.

[View Python example for P33](references/P33.py.txt)

### Retry multiplication

#### Arrange

Instrument attempts at the caller, gateway and downstream adapter.
Inject one transient failure at the destination.

#### Exercise the boundary

Enable retries in two layers temporarily in a test.
Count received calls and measure time left after backoff.

#### Inspect the outcome

Assign one retry owner and repeat.
Confirm the total fits the caller budget and that an unsafe write
never repeats on an ambiguous result.

### A45 · Resilience Patterns

Use capped exponential delay with full jitter.
Honor a retry hint only within the caller's remaining time.
A breaker rejects calls during an outage while a bulkhead limits
concurrent load.
Do not count validation failures as dependency outages.

Simulate a timeout after remote acceptance, a 429, a sustained 503 and
caller cancellation.
Observe the total elapsed time, number of sends and deduplicated
effects.

### Review against A45

Allocate connect, per-attempt and total request budgets.
Identify the retry owner and which operations tolerate replay.
Count attempts made by the SDK as well as the application.

Retries hide short outages but multiply load during sustained failure.

### Regression check

Use a mock transport to simulate a connect timeout followed by success
and a permanent 422.
Confirm two and one attempts respectively.

## Anti-Pattern

Repeating a non-idempotent POST after a lost response.

## Verification

Inject a slow connect, pool exhaustion, an HTTP 422 and a lost
response after acceptance.
Assert the exact number of sends, deadline propagation, cancellation
and public error for each input.
