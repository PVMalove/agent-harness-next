---
id: S24
title: C# — ASP.NET Core Request Context
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S24.cs.txt
    kind: code
implements: [A30]
related: [C09]
---
# C# — ASP.NET Core Request Context

## Scope

ASP.NET Core receives an external correlation header.

## Implementation Rules

1. Accept only a bounded identifier with an approved format.
2. Start an ILogger scope before the first access log and include Activity.Current identifiers.
3. End the scope after the request.

## Good Example

[View C# example for S24](references/S24.cs.txt)

## Anti-Pattern

Replacing a trusted trace context with a caller-controlled request identifier.

## Verification

Run two parallel requests with distinct GUIDs and one invalid header. Check response IDs and absence of leaked scope values.
