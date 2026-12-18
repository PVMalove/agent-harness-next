---
id: S31
title: C# — Optional MediatR Pipeline Behaviors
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
    path: standards/first-party/csharp/references/S31.cs.txt
    kind: code
implements:
  - A05
  - A28
related:
  - C06
---
# C# — Optional MediatR Pipeline Behaviors

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A05 · Local CQRS](../architecture/A05-cqrs-local.md)
- [A28 · Boundary Validation and DTOs](../architecture/A28-boundary-validation-and-dto.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [S02 · Domain Entities](S02-domain-entities.md)

A project already uses MediatR for local dispatch.

## Implementation Rules

1. Use behaviors only where MediatR is already the dispatcher.
2. Register open generics in the intended order.
3. Apply transaction behavior only to commands that own a write.

## Good Example

A validation failure should return before opening a transaction.
For an accepted command the transaction wraps the handler and commits
only on success.

[View C# example for S31](references/S31.cs.txt)

### Replacing a validation behavior

#### Arrange

Resolve the closed command handler through the
production registration method.
Record validation, transaction entry, handler entry,
commit and disposal in a test sink.

#### Exercise the boundary

Send a rejected command and then a valid one.
Throw inside the handler on a third call.
Repeat with a query that must never open the write
transaction.

#### Inspect the outcome

The rejected command reaches validation exactly once.
Success records a single commit.
The exception leaves no committed write and releases
the scope.
If the first trace contains two validations, inspect
registration for both a behavior and a decorator.

### A05 · Local CQRS

A deactivation command returns an operation ID.
A status query accepts that ID and returns the current view.
Neither operation needs a broker or a mediator for local dispatch.

Trace the query dependency graph.
Reject an import of a write repository, commit path or outbox
publisher in the read path.

### A28 · Boundary Validation and DTOs

An endpoint extracts authenticated identity and binds request values.
Python DTOs map into application inputs.
The .NET profile validates the command in an application decorator.
Both paths preserve domain checks for non-HTTP callers.

Send the same malformed and semantically invalid values through each
supported entry point.
Assert no store call on structural rejection and no committed change
on a domain failure.

### Review against A05

Separate write and read contracts inside the owning service before
considering separate databases.
Name each operation after its business effect or view.

A separate read database needs a lag policy and a rebuild procedure.

## Anti-Pattern

Introducing a second mediator solely for logging or swallowing handler
exceptions inside an audit behavior.

## Verification

Record entry and exit order for success, failure and cancellation.
Check that a second decorator chain does not repeat validation or
begin a nested transaction.
