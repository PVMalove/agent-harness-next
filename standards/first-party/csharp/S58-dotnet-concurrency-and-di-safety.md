---
id: S58
title: C# — .NET Concurrency and DI Safety
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S58.cs.txt
    kind: code
implements: [A13, A55]
related: [C06]
---
# C# — .NET Concurrency and DI Safety

## Scope

A .NET worker consumes concurrent jobs with scoped services.

## Implementation Rules

1. Use bounded Channels for backpressure and create a scope per operation.
2. Await each ValueTask once.
3. Read IOptionsMonitor at a documented boundary and keep scoped objects out of singleton Lazy instances.

## Good Example

[View C# example for S58](references/S58.cs.txt)

## Anti-Pattern

Blocking on Task.Result while holding a pool thread or caching a scoped dependency in a global Lazy.

## Verification

Fill the channel and cancel a waiting writer. Check bounded memory, scope disposal, stable thread pool queue length and new settings on the next job.
