---
id: A20
title: Hexagonal Ports and Adapters
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A20.py.txt
    kind: code
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A20.cs.txt
    kind: code
related:
  - A03
---
# Hexagonal Ports and Adapters

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A03 · Layers and Dependency Rule](A03-layers-and-dependency-rule.md)

A use case has multiple entry points or external dependencies.

## Normative Rules

1. Start with the use case signature.
2. Model an inbound operation for the caller and a narrow outbound
   capability for each external effect.
3. Keep the interfaces with the policy that uses them.

## Boundary Constraints

An upload command takes validated metadata and a stream.
The storage port returns a durable object key.
The MinIO adapter converts provider responses, and the host obtains
credentials.

## Example

[Python](references/A20.py.txt) · [C#](references/A20.cs.txt)

### Replacing an integration

#### Arrange

Define a test that asks a port for a quote with an expiry and a
currency.
Use the same inputs against both adapters.

#### Exercise the boundary

Have one provider return a successful empty response and the other time
out.
Translate each at its adapter boundary.

#### Inspect the outcome

The application can distinguish no quote from an unavailable provider
without inspecting an HTTP status or SDK exception.

### S16 · C# — Hexagonal Ports

Define a port in the layer that needs the capability.
Use domain values or application records in its signature.
Keep provider exceptions and SDK types inside the adapter.

### P16 · Python — Hexagonal Ports

Declare narrow Protocol interfaces in core/application/ports.py.
Use domain IDs, immutable views and explicit absence semantics.
Keep provider clients and response classes in infrastructure.
Supply the adapter at host composition and keep a read-only protocol
separate from a projection writer.

### A03 · Layers and Dependency Rule

A repository contract can belong to the domain when the aggregate owns
the abstraction.
Application-specific readers and integration ports belong to
Application.
Neither boundary may expose an ORM session, transport DTO or provider
exception as its protocol.
A host must not import a sibling host.
Use the host-neutral telemetry package for non-web processes.

Fail the build if a domain import reaches infrastructure, even through a
barrel module.

## Trade-offs

An explicit port makes substitution cheap but adds little for a pure
local calculation.

## Verification Signals

Run the same handler against a recording adapter and a provider
integration fixture.
Simulate timeout, invalid input and cancellation without importing the
SDK into Core.

## Anti-Patterns

Copying a vendor client interface into the domain.
