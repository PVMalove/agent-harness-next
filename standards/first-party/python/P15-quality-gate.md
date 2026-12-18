---
id: P15
title: Python — Quality Gate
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
    path: standards/first-party/python/references/P15.py.txt
    kind: code
related:
  - C07
---
# Python — Quality Gate

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [C07 · Definition of Done](../common/C07-definition-of-done.md)
- [P14 · Service Tests with pytest](P14-testing-pytest.md)
- [P21 · Service Roles in Docker Compose](P21-docker-compose-python-services.md)
- [P36 · Locust Load Tests](P36-locust-load-tests.md)

CI checks a Python workspace.

## Implementation Rules

1. Use the project's locked environment and actual check entry
   point.
2. Run Ruff lint, format verification, strict static analysis and
   pytest with nonzero failures preserved.
3. Inspect the configured package paths before selecting a narrower
   command.
4. Keep service and library checks in the same release gate.

## Good Example

The example shows how a check target can stop at the first failing
command.
Match the workspace's existing runner and declared tools.
A passing formatter does not establish type correctness or
behavioral coverage.

[View Python example for P15](references/P15.py.txt)

### Tests importing the wrong checkout

#### Arrange

Build the current package and create an isolated
environment for its tests.
Record the interpreter, lockfile and module origin used
by the test command.

#### Exercise the boundary

Start the runner outside the repository with a clean
import path.
Compare the imported module location with the workspace
member or installed wheel that the test intends to
exercise.

#### Inspect the outcome

A local checkout left on the import path can mask an
omitted package.
Confirm that a missing module fails during collection
and that the restored build executes the expected test
count with the pinned interpreter.

### A17 · Testing Strategy

Make boundaries executable.
Inspect imports or assembly references, validate each host's
dependency graph and include a deliberately invalid fixture to prove
the check detects the breach.

Run the domain suite with external clients absent.
Run the integration case against the target database engine,
including the provider-specific concurrency conflict.

### Review against A17

Classify each rule by the lowest level that can disprove it.
Use pure tests for aggregate transitions, a real provider for SQL
semantics, loopback HTTP for binding and a cross-service test for
delivery.

A small integration suite takes longer per case but catches mapping
errors that mocks hide.

### Regression check

Run make check in a clean environment.
Introduce an untyped function in a fixture and verify strict
checking stops the gate.

## Anti-Pattern

Running a formatter that rewrites CI files and exits successfully
without detecting drift.

## Verification

Run the declared check target from a clean checkout.
Prove an untyped function, formatting difference and failing
assertion each fail the appropriate stage.
Check that the gate leaves tracked files unchanged.
