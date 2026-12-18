---
id: S08
title: C# — ASP.NET Adapters
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S08.cs.txt
    kind: code
implements: [A07]
related: [C06]
---
# C# — ASP.NET Adapters

## Scope

ASP.NET Core exposes an application operation.

## Implementation Rules

1. Bind input at the endpoint.
2. Map typed outcomes to the documented envelope or negotiated ProblemDetails and propagate RequestAborted.
3. Handle unexpected exceptions centrally.

## Good Example

[View C# example for S08](references/S08.cs.txt)

## Anti-Pattern

Returning the EF entity or exception object from a controller.

## Verification

Check serialization, missing IDs, a canceled request and a simulated outage. Verify the response excludes stack traces.
