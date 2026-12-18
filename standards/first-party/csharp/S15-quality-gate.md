---
id: S15
title: C# — Quality Gate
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
    path: standards/first-party/csharp/references/S15.cs.txt
    kind: code
related:
  - C07
---
# C# — Quality Gate

## Scope

A .NET solution enters CI.

## Implementation Rules

1. Pin the SDK and restore packages through the solution
   entry point.
2. Build the configuration used by CI before running
   tests with --no-build.
3. Preserve diagnostics for each failed project.

## Good Example

A successful domain test run says nothing about a
missing worker registration.
Include every deployable host in the build and run
composition checks for each role.

[View C# example for S15](references/S15.cs.txt)

### Catching a missing commit

#### Arrange

Arrange a persisted aggregate through a fixture and
invoke its handler in a separate scope.

#### Exercise the boundary

Suppress the commit in a test double or mutation.
Compare the returned response with a fresh database
read.

#### Inspect the outcome

An invariant test may still pass.
The adapter test must detect missing durable state
without depending on test order.

### A17 · Testing Strategy

Make boundaries executable.
Inspect imports or assembly references, validate each
host's dependency graph and include a deliberately
invalid fixture to prove the check detects the breach.

Run the domain suite with external clients absent.
Run the integration case against the target database
engine, including the provider-specific concurrency
conflict.

### Review against A17

Classify each rule by the lowest level that can disprove
it.
Use pure tests for aggregate transitions, a real
provider for SQL semantics, loopback HTTP for binding
and a cross-service test for delivery.

A small integration suite takes longer per case but
catches mapping errors that mocks hide.

### Regression check

Use a solution with committed lockfiles.
Inject a nullable dereference in a fixture and verify
the build fails before tests.

## Anti-Pattern

Suppressing nullable warnings across a project to
silence one uninitialized property.

## Verification

Start from a clean checkout.
Check the exit status and discovered test count for each
expected suite.
Investigate a green run with zero tests.
