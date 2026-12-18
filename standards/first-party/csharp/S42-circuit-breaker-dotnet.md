---
id: S42
title: C# — Circuit Breaker .NET
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S42.cs.txt
    kind: code
implements: [A54]
related: [C06]
---
# C# — Circuit Breaker .NET

## Scope

A .NET dependency fails repeatedly.

## Implementation Rules

1. Keep closed, open and half-open transitions under a short Lock.
2. Use TimeProvider for elapsed time and admit one probe.
3. Emit state changes through OpenTelemetry outside the lock.

## Good Example

[View C# example for S42](references/S42.cs.txt)

## Anti-Pattern

Holding a lock across network IO or resetting the breaker from an unrelated late success.

## Verification

Call Trip at the threshold. Advance fake time and race 50 callers. Only the active probe may recover or reopen the circuit.
