---
id: A03
title: Layers and Dependency Rule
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
    path: issues/834
    kind: spec
related:
  - A20
---
# Layers and Dependency Rule

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A20 · Hexagonal Ports and Adapters](A20-hexagonal-ports-and-adapters.md)

A use case needs persistent data and a transport.

## Normative Rules

1. Divide src/ into Core, Infrastructure and Hosts. Within Core,
   separate the domain from application use cases.
2. Keep entities, value objects, domain errors, events and
   invariant checks in Domain. Give Application the commands,
   queries, validators, handlers and outbound capabilities that
   they use.
3. Implement the ports in Infrastructure. Keep persistence
   mappings, migrations, message clients and provider-specific
   configuration outside Core.
4. Give each process its own composition root in Hosts. Only that
   root may wire use cases to concrete adapters. Keep HTTP types
   at the API boundary.

## Boundary Constraints

A repository contract can belong to the domain when the aggregate
owns the abstraction.
Application-specific readers and integration ports belong to
Application.
Neither boundary may expose an ORM session, transport DTO or
provider exception as its protocol.
A host must not import a sibling host.
Use the host-neutral telemetry package for non-web processes.

## Example

An arrow denotes a compile-time dependency.
At runtime an application handler calls the interface; the host
supplies its implementation.

```text
Host.Api          -> Application -> Domain
Host.Api (setup)  -> Infrastructure -> Core contracts
Host.OutboxWorker -> event store adapter + messaging adapter
Host.Migrator     -> migration runner + schema credentials
```

For a profile update, the endpoint authenticates the caller and
builds the command.
The application handler calls the profile port.
The persistence adapter loads the aggregate and commits the
change.
The domain never reads the current HTTP request.

### Changing the persistence provider

#### Arrange

List the public signatures reached from a command handler.
Include nested types in results and exceptions.

#### Exercise the boundary

Substitute a second store implementation in composition.
Check whether any handler now needs a provider import.

#### Inspect the outcome

Compile the application alone.
If a query exposes a provider expression, replace it with a named
query contract and test both adapters.

## Trade-offs

Mapping types costs code but lets storage and wire formats evolve
separately.

## Verification Signals

Fail the build if a domain import reaches infrastructure, even
through a barrel module.

## Anti-Patterns

Calling a route handler from a domain method.
