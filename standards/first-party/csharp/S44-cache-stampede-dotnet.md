---
id: S44
title: C# — Cache Stampede Protection
audience: [developer, code-review]
languages: [csharp]
technologies: [redis]
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S44.cs.txt
    kind: code
implements: [A56]
related: [C06]
---
# C# — Cache Stampede Protection

## Scope

Concurrent .NET callers refresh the same missing key.

## Implementation Rules

1. Share one in-flight task per process and key.
2. Across replicas acquire a short Redis lease with a monotonic epoch.
3. Check the active epoch atomically in Lua before replacement.

## Good Example

[View C# example for S44](references/S44.cs.txt)

## Anti-Pattern

Allowing cancellation of one waiter to cancel a shared refresh for every caller.

## Verification

Pause the old loader until a successor publishes. Confirm its stale epoch fails and retry after a failed shared task.
