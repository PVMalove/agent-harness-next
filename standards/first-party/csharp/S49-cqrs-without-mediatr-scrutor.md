---
id: S49
title: C# — Typed CQRS Handlers with Scrutor
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S49.cs.txt
    kind: code
implements: [A05, A13]
related: [C06]
---
# C# — Typed CQRS Handlers with Scrutor

## Scope

A .NET service registers handlers without MediatR.

## Implementation Rules

1. Scan the application assembly for closed handler implementations using Scrutor.
2. Register decorators in a tested order.
3. Keep request binding in the endpoint and measure allocations before optimizing BindAsync.

## Good Example

[View C# example for S49](references/S49.cs.txt)

## Anti-Pattern

Scanning every loaded assembly and registering decorators again as ordinary handlers.

## Verification

Resolve the closed service for Reserve and verify metrics wrap validation and one command invocation. Benchmark the binder on representative requests.
