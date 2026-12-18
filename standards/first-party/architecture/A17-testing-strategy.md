---
id: A17
title: Testing Strategy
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
    path: standards/first-party/architecture/references/A17.py.txt
    kind: code
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A17.cs.txt
    kind: code
related:
  - A03
---
# Testing Strategy

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A03 · Layers and Dependency Rule](A03-layers-and-dependency-rule.md)

A change affects business logic and a remote adapter.

## Normative Rules

1. Classify each rule by the lowest level that can disprove it.
2. Use pure tests for aggregate transitions, a real provider for SQL
   semantics, loopback HTTP for binding and a cross-service test for
   delivery.

## Boundary Constraints

Make boundaries executable.
Inspect imports or assembly references, validate each host's dependency
graph and include a deliberately invalid fixture to prove the check
detects the breach.

## Example

[Python](references/A17.py.txt) · [C#](references/A17.cs.txt)

### Catching a missing commit

#### Arrange

Arrange a persisted aggregate through a fixture and invoke its handler
in a separate scope.

#### Exercise the boundary

Suppress the commit in a test double or mutation.
Compare the returned response with a fresh database read.

#### Inspect the outcome

An invariant test may still pass.
The adapter test must detect missing durable state without depending on
test order.

### S14 · C# — Service Tests with xUnit

Put pure invariant tests in the domain project.
Exercise application decorators through the registered handler.
Reserve real database and HTTP fixtures for adapter contracts.

### P14 · Python — Service Tests with pytest

Use pytest fixtures at the narrowest mutable scope.
Keep pure aggregate tests free of imports from hosts.
Use real PostgreSQL, Redis or RabbitMQ fixtures for behavior that a fake
cannot prove.
Add structural tests for imports, query purity and stable error codes.
Keep one end-to-end test per critical cross-process outcome.

### C06 · Standards Review Checklist

Resolve the effective standard by ID, audience, language, tier and
technologies.
Read the base and any active local extension or replacement.
Check the referenced ADR before treating an exception as intentional.
Flag theory-only guidance as unverified.
If no library is installed, cite the project's own applicable contract
and state the gap.

## Trade-offs

A small integration suite takes longer per case but catches mapping
errors that mocks hide.

## Verification Signals

Run the domain suite with external clients absent.
Run the integration case against the target database engine, including
the provider-specific concurrency conflict.

## Anti-Patterns

Testing a unique constraint only with an in-memory list.
