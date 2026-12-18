---
id: A20
title: Hexagonal Ports and Adapters
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A20.py.txt
    kind: code
related: [A03]
---
# Hexagonal Ports and Adapters

## Scope

A use case has multiple entry points or external dependencies.

## Normative Rules

1. Define inbound operations in application terms.
2. Place outbound ports with the code that needs them.

## Boundary Constraints

An adapter translates vendor failures into port outcomes. No SDK object may cross the port.

## Example

[View Python example for A20](references/A20.py.txt)

## Trade-offs

An explicit port makes substitution cheap but adds little for a pure local calculation.

## Verification Signals

Drive the same reservation use case from HTTP and a queue with no transport types in the handler.

## Anti-Patterns

Copying a vendor client interface into the domain.
