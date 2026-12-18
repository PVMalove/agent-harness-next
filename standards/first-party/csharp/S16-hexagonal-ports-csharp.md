---
id: S16
title: C# — Hexagonal Ports
audience:
  - developer
  - code-review
languages:
  - csharp
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S16.cs.txt
    kind: code
implements:
  - A20
related:
  - C06
---
# C# — Hexagonal Ports

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A20 · Hexagonal Ports and Adapters](../architecture/A20-hexagonal-ports-and-adapters.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [S01 · Solution Layout](S01-solution-layout.md)
- [S09 · Dependency Injection with Microsoft.Extensions](S09-di-microsoft-extensions.md)

A .NET use case calls an external store.

## Implementation Rules

1. Define a port in the layer that needs the capability.
2. Use domain values or application records in its
   signature.
3. Keep provider exceptions and SDK types inside the
   adapter.

## Good Example

A stock lookup reports availability or a classified
failure.
An unavailable database cannot answer whether stock is
zero.
Preserve this distinction in both the fake and SQL
adapter.

[View C# example for S16](references/S16.cs.txt)

### Replacing an integration

#### Arrange

Define a test that asks a port for a quote with an expiry
and a currency.
Use the same inputs against both adapters.

#### Exercise the boundary

Have one provider return a successful empty response and
the other time out.
Translate each at its adapter boundary.

#### Inspect the outcome

The application can distinguish no quote from an
unavailable provider without inspecting an HTTP status or
SDK exception.

### A20 · Hexagonal Ports and Adapters

An upload command takes validated metadata and a stream.
The storage port returns a durable object key.
The MinIO adapter converts provider responses, and the
host obtains credentials.

Run the same handler against a recording adapter and a
provider integration fixture.
Simulate timeout, invalid input and cancellation without
importing the SDK into Core.

### Review against A20

Start with the use case signature.
Model an inbound operation for the caller and a narrow
outbound capability for each external effect.
Keep the interfaces with the policy that uses them.

An explicit port makes substitution cheap but adds little
for a pure local calculation.

### Regression check

Replace the adapter with a recording fake.
Check cancellation propagation and reject references to
the SDK from Application.

## Anti-Pattern

Returning an S3 SDK response from the application
interface.

## Verification

Run the same contract against each implementation for an
unknown item, zero stock and a cancelled lookup.
