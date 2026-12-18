---
id: S31
title: C# — Optional MediatR Pipeline Behaviors
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S31.cs.txt
    kind: code
implements: [A05, A28]
related: [C06]
---
# C# — Optional MediatR Pipeline Behaviors

## Scope

A project already uses MediatR for local dispatch.

## Implementation Rules

1. Keep the typed-handler path as the default for new services.
2. In a MediatR host, register validation, logging and exception behavior explicitly and call the continuation once.
3. Avoid per-request reflection.

## Good Example

[View C# example for S31](references/S31.cs.txt)

## Anti-Pattern

Introducing a second mediator solely for logging or swallowing handler exceptions inside an audit behavior.

## Verification

Record pipeline order in a test. Reject invalid input before handler entry and check a valid request invokes the handler once.
