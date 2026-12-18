---
id: S30
title: C# — Modular Monolith
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S30.cs.txt
    kind: code
implements: [A37]
related: [C06]
---
# C# — Modular Monolith

## Scope

A modular monolith shares one .NET process.

## Implementation Rules

1. Give each module Domain, Application, Infrastructure and Presentation projects.
2. Publish PublicApi for synchronous requests and IntegrationEvents for asynchronous communication.
3. Keep module options and schemas separate.

## Good Example

[View C# example for S30](references/S30.cs.txt)

## Anti-Pattern

Referencing Billing.Infrastructure from Orders to join another module’s DbSet.

## Verification

Inspect project references for forbidden infrastructure edges. Replace IBillingQueries with a fake and start the consuming module.
