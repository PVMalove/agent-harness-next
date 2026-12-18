---
id: S51
title: C# — MassTransit Sagas with EF Core
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S51.cs.txt
    kind: code
implements: [A63, A12]
related: [C06]
---
# C# — MassTransit Sagas with EF Core

## Scope

A MassTransit saga coordinates checkout through EF Core.

## Implementation Rules

1. Correlate by durable order ID.
2. Persist saga state, timeout identity and outgoing commands with an EF outbox in a dedicated worker.
3. Check compensation versions before releasing resources.

## Good Example

[View C# example for S51](references/S51.cs.txt)

## Anti-Pattern

Issuing a cancellation for every late timeout without reading the current state.

## Verification

Deliver a timeout for reservation 3 after reservation 4 succeeds. Check no release. Restart between transition and send and verify one effect.
