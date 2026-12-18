---
id: S38
title: C# — HTTP Resilience and Retry Budgets
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S38.cs.txt
    kind: code
implements: [A45]
related: [C06]
---
# C# — HTTP Resilience and Retry Budgets

## Scope

A typed HTTP client handles transient outages.

## Implementation Rules

1. Keep resilience in one DelegatingHandler per client.
2. Bound total elapsed time and use full jitter with capped exponential delay.
3. Respect Retry-After only if it fits the remaining budget.

## Good Example

[View C# example for S38](references/S38.cs.txt)

## Anti-Pattern

Layering a custom retry handler over a second Polly retry policy or reusing a sent HttpRequestMessage.

## Verification

With a fake handler, count attempts on a safe GET, a 429 and an unsafe POST. Verify cancellation interrupts backoff.
