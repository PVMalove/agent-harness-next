---
id: A03
title: Layers and Dependency Rule
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A20]
---
# Layers and Dependency Rule

## Scope

A use case needs persistent data and a transport.

## Normative Rules

1. Keep dependencies directed toward the domain.
2. Let the composition root connect concrete adapters to application interfaces.

## Boundary Constraints

Contracts carry serializable values. Domain code must run without an HTTP server or ORM.

## Example

```text
http -> application -> domain
postgres -> application.ports
bootstrap -> http, postgres
```

## Trade-offs

Mapping types costs code but lets storage and wire formats evolve separately.

## Verification Signals

Fail the build if a domain import reaches infrastructure, even through a barrel module.

## Anti-Patterns

Calling a route handler from a domain method.
