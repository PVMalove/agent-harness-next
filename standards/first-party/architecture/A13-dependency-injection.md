---
id: A13
title: Dependency Injection
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A13.py.txt
    kind: code
related: [A20]
---
# Dependency Injection

## Scope

A process constructs clients, handlers and per-operation resources.

## Normative Rules

1. Register adapters at one composition root per host.
2. Close resources in reverse ownership order.

## Boundary Constraints

Keep container APIs outside the domain and application. A singleton cannot retain a request session.

## Example

[View Python example for A13](references/A13.py.txt)

## Trade-offs

Explicit constructors expose dependencies at the cost of additional wiring.

## Verification Signals

Resolve two concurrent requests. Check that clients can share pools while transactions remain distinct.

## Anti-Patterns

Resolving a database session from a global container inside an entity.
