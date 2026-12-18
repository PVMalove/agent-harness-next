---
id: S03
title: C# — Result Type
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
    path: standards/first-party/csharp/references/S03.cs.txt
    kind: code
implements:
  - A06
related:
  - C06
---
# C# — Result Type

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [S04 · Commands, Queries and Handlers](S04-commands-queries-handlers.md)
- [S08 · ASP.NET Adapters](S08-aspnet-adapters.md)
- [S20 · DTO Validation](S20-dto-validation.md)
- [A06 · Result and Errors](../architecture/A06-result-and-errors.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

A command can fail for an expected business reason.

## Implementation Rules

1. Represent an expected rejection with a DomainError from the owning
   domain or application error catalog. Give it a stable Code, safe
   Description, ErrorType and, for field errors, InvalidField.
2. Return `CSharpFunctionalExtensions.Result<T, DomainError>` for a value
   and `UnitResult<DomainError>` for a command without a payload. Use
   IsFailure before accessing Error and read Value only on success.
3. Preserve the original error when mapping a successful domain object
   to a view. A missing record and a rejected transition are separate
   outcomes. Never turn either into a default Guid or a Boolean.
4. Let unexpected storage faults and caller cancellation propagate to
   their technical boundaries. Map expected errors to HTTP once in the
   host, using the shared error mapper in S08.

## Good Example

For account deactivation the success value is the operation ID.
The account may still be active until reconciliation finishes.
A missing user maps to NotFound.
An operation incompatible with the current state maps to Conflict.
A timeout while loading the user establishes neither condition.

[Construct a typed identifier and propagate its error](references/S03.cs.txt)

The command in S04 consumes typed results.
S20 validates the command before dispatch.
S08 converts the result into a wire response.

### A rejected operation identifier

#### Arrange

Create a domain error with a stable validation code, a
safe description and an invalid field.
Construct a failed typed result using this error.
Prepare a second result containing a valid operation
identifier.

#### Exercise the boundary

Project the identifier to a route segment through the
function in the example.
Repeat with Guid.Empty.
Set a breakpoint in the success mapping and count how
often it executes.

#### Inspect the outcome

The valid identifier yields its canonical string.
The failed branch keeps the original code and field
without reading Value.
No HTTP status enters the value object.
Repeat with a changed description to catch accidental
branching on localized text.

### A06 · Result and Errors

A repeat that the contract defines as idempotent can return the original
ID or a successful unchanged flag.
A conflicting reuse of a key returns a typed rejection.
A lost response leaves the outcome unknown.

Pass a successful false value through the adapter.
Verify it is not classified as a failure.
Change the display language and verify the machine code stays stable.

## Anti-Pattern

Catching a database timeout and returning a product_missing error.

## Verification

Pass an empty identifier and assert the exact code, field and error type
without parsing the description.
Pass a valid identifier and compare the returned value to the input.
Simulate a missing user, a state conflict, a storage exception and
cancellation.
Verify each takes a distinct path.
For an idempotent operation, document whether a repeat yields the
original operation ID or a conflict.
Do not infer that choice from a Boolean.
