---
id: S38
title: C# — HTTP Resilience and Retry Budgets
audience:
  - developer
  - code-review
languages:
  - csharp
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S38.cs.txt
    kind: code
implements:
  - A45
related:
  - C06
---
# C# — HTTP Resilience and Retry Budgets

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A45 · Resilience Patterns](../architecture/A45-resilience-patterns.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [S22 · Telegram and External Clients](S22-telegram-and-external-clients.md)
- [S23 · S3 Object Storage](S23-object-storage-s3-client.md)

A typed HTTP client handles transient outages.

## Implementation Rules

1. Configure resilience on a named or typed client.
2. Set an overall deadline and a shorter attempt timeout.
3. Exclude unsafe writes from automatic retries unless the
   receiver enforces idempotency.

## Good Example

A transient read failure may leave time for a second
attempt.
Include backoff in the remaining budget and stop when
another attempt would exceed the caller deadline.

[View C# example for S38](references/S38.cs.txt)

### Retry multiplication

#### Arrange

Instrument attempts at the caller, gateway and downstream
adapter.
Inject one transient failure at the destination.

#### Exercise the boundary

Enable retries in two layers temporarily in a test.
Count received calls and measure time left after backoff.

#### Inspect the outcome

Assign one retry owner and repeat.
Confirm the total fits the caller budget and that an unsafe
write never repeats on an ambiguous result.

### A45 · Resilience Patterns

Use capped exponential delay with full jitter.
Honor a retry hint only within the caller's remaining time.
A breaker rejects calls during an outage while a bulkhead
limits concurrent load.
Do not count validation failures as dependency outages.

Simulate a timeout after remote acceptance, a 429, a
sustained 503 and caller cancellation.
Observe the total elapsed time, number of sends and
deduplicated effects.

### Review against A45

Allocate connect, per-attempt and total request budgets.
Identify the retry owner and which operations tolerate
replay.
Count attempts made by the SDK as well as the application.

Retries hide short outages but multiply load during
sustained failure.

### Regression check

With a fake handler, count attempts on a safe GET, a 429 and
an unsafe POST.
Verify cancellation interrupts backoff.

## Anti-Pattern

Layering a custom retry handler over a second Polly retry
policy or reusing a sent HttpRequestMessage.

## Verification

Use a controlled HTTP handler to count attempts for timeout,
throttling and caller cancellation.
Check that nested policies cannot multiply retries.
