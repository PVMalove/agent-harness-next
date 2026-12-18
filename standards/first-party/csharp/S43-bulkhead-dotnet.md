---
id: S43
title: C# — Dependency Isolation
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S43.cs.txt
    kind: code
implements: [A55]
related: [C06]
---
# C# — Dependency Isolation

## Scope

.NET hosts compete for a constrained dependency.

## Implementation Rules

1. Isolate heavy workers in separate hosts with host-neutral telemetry.
2. Budget independent pools and SemaphoreSlim limits per dependency.
3. Return 503 before an unbounded wait.

## Good Example

[View C# example for S43](references/S43.cs.txt)

## Anti-Pattern

Registering a fresh semaphore per request so that every caller sees free permits.

## Verification

Register the budget as a singleton. Hold eight reads open and check the ninth fails while another dependency continues.
