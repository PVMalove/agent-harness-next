---
id: P16
title: Python — Hexagonal Ports
audience:
  - developer
  - code-review
languages:
  - python
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P16.py.txt
    kind: code
implements:
  - A20
related:
  - C06
---
# Python — Hexagonal Ports

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A20 · Hexagonal Ports and Adapters](../architecture/A20-hexagonal-ports-and-adapters.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [P01 · Project Layout](P01-project-layout.md)
- [P09 · Composition with Dependency Injector](P09-di-dependency-injector.md)

Application code needs an outbound Python port.

## Implementation Rules

1. Declare narrow Protocol interfaces in core/application/ports.py.
2. Use domain IDs, immutable views and explicit absence semantics.
3. Keep provider clients and response classes in infrastructure.
4. Supply the adapter at host composition and keep a read-only protocol
   separate from a projection writer.

## Good Example

An owner lookup returns an OwnerSnapshot or None.
A consumer that updates that view receives a separate writer capability.
A query depending only on the lookup cannot call an update method
through its declared interface.

[View Python example for P16](references/P16.py.txt)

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

### A20 · Hexagonal Ports and Adapters

An upload command takes validated metadata and a stream.
The storage port returns a durable object key.
The MinIO adapter converts provider responses, and the host obtains
credentials.

Run the same handler against a recording adapter and a provider
integration fixture.
Simulate timeout, invalid input and cancellation without importing the
SDK into Core.

### Review against A20

Start with the use case signature.
Model an inbound operation for the caller and a narrow outbound
capability for each external effect.
Keep the interfaces with the policy that uses them.

An explicit port makes substitution cheap but adds little for a pure
local calculation.

### Regression check

Run the use case with FixedStock and the real adapter under the same
contract.
Check application imports exclude SDKs.

## Anti-Pattern

Returning an ORM query from a Protocol and requiring the caller to
select a session.

## Verification

Run a contract test against a deterministic fake and the real store.
Compare missing data, timeout and rejected access.
Use static checks to reject an adapter that returns a session-backed row
instead of a snapshot.
