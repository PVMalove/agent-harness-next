---
id: S34
title: C# — gRPC Between Services
audience: [developer, code-review]
languages: [csharp]
technologies: [grpc]
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S34.cs.txt
    kind: code
implements: [A40]
related: [C06]
---
# C# — gRPC Between Services

## Scope

A .NET service calls another through gRPC.

## Implementation Rules

1. Version the proto contract and reserve removed field numbers.
2. Register typed clients with the client factory.
3. Pass a deadline and cancellation, and retry only safe operations within the remaining budget.

## Good Example

[View C# example for S34](references/S34.cs.txt)

## Anti-Pattern

Constructing a new channel per request or retrying a non-idempotent RPC on every status.

## Verification

Substitute the client at the port. Simulate DeadlineExceeded, NotFound and cancellation and verify different mappings.
