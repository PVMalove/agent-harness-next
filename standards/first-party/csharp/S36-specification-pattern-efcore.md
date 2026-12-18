---
id: S36
title: C# — Specifications in EF Core
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S36.cs.txt
    kind: code
implements: [A42]
related: [C06]
---
# C# — Specifications in EF Core

## Scope

Multiple EF Core reads share a selection criterion.

## Implementation Rules

1. Keep the specification as typed values or a translatable predicate.
2. Apply it to IQueryable inside the adapter and materialize a bounded projection before returning.

## Good Example

[View C# example for S36](references/S36.cs.txt)

## Anti-Pattern

Calling AsEnumerable before applying tenant and eligibility filters.

## Verification

Inspect generated SQL and compare results across cutoff equality, paid invoices and foreign tenants.
