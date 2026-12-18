---
id: P14
title: Python — Service Tests with pytest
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
    path: standards/first-party/python/references/P14.py.txt
    kind: code
implements:
  - A17
related:
  - C06
---
# Python — Service Tests with pytest

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A17 · Testing Strategy](../architecture/A17-testing-strategy.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [P15 · Quality Gate](P15-quality-gate.md)
- [P21 · Service Roles in Docker Compose](P21-docker-compose-python-services.md)

A pytest suite covers a service change.

## Implementation Rules

1. Use pytest fixtures at the narrowest mutable scope.
2. Keep pure aggregate tests free of imports from hosts.
3. Use real PostgreSQL, Redis or RabbitMQ fixtures for behavior that a
   fake cannot prove.
4. Add structural tests for imports, query purity and stable error
   codes.
5. Keep one end-to-end test per critical cross-process outcome.

## Good Example

Use a deliberate violation to test a structural rule.
An AST check must handle import and from-import forms and fail when it
scans no files.
Inspect re-exports separately when they can hide transitive imports.

[View Python example for P14](references/P14.py.txt)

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

### A17 · Testing Strategy

Make boundaries executable.
Inspect imports or assembly references, validate each host's dependency
graph and include a deliberately invalid fixture to prove the check
detects the breach.

Run the domain suite with external clients absent.
Run the integration case against the target database engine, including
the provider-specific concurrency conflict.

### Review against A17

Classify each rule by the lowest level that can disprove it.
Use pure tests for aggregate transitions, a real provider for SQL
semantics, loopback HTTP for binding and a cross-service test for
delivery.

A small integration suite takes longer per case but catches mapping
errors that mocks hide.

### Regression check

Run the suite twice in different orders.
Add a forbidden import in a fixture and verify the diagnostic names the
file.

## Anti-Pattern

Using shared mutable fixtures that require tests to run in creation
order.

## Verification

Run isolated tests and the complete suite in a different order.
Test rollback, a malformed payload and duplicate delivery with a new
connection or consumer.
Check that failed fixtures do not leave shared state.
