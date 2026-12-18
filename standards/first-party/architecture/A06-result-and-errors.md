---
id: A06
title: Result and Errors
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
  - A07
---
# Result and Errors

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [C03 · Error Code Registry](../common/C03-error-code-registry.md)
- [A07 · HTTP Contract](A07-http-contract.md)

A caller must distinguish business rejection from infrastructure
failure.

## Normative Rules

1. Write the outcomes of the use case before selecting HTTP codes.
2. Distinguish a successful no-op, invalid input, absent resource,
   forbidden action, conflicting state and dependency failure.

## Boundary Constraints

A repeat that the contract defines as idempotent can return the original
ID or a successful unchanged flag.
A conflicting reuse of a key returns a typed rejection.
A lost response leaves the outcome unknown.

## Example

```json
{"error":{"code":"stock_exhausted","retryable":false}}
```

### A successful empty value

#### Arrange

Use a command that reports whether it changed a preference.
Set the preference twice to the same value.

#### Exercise the boundary

Compare the second result with a forbidden change and an unavailable
store.
Only one of these outcomes is an expected rejection.

#### Inspect the outcome

Check the success flag before reading the payload.
Preserve false on the second call, the rejection code on denial and the
exception on outage.

### S03 · C# — Result Type

Represent an expected rejection with a DomainError from the owning
domain or application error catalog.
Give it a stable Code, safe Description, ErrorType and, for field
errors, InvalidField.
Return `CSharpFunctionalExtensions.Result<T, DomainError>` for a value and
`UnitResult<DomainError>` for a command without a payload.
Use IsFailure before accessing Error and read Value only on success.
Preserve the original error when mapping a successful domain object to a
view.
A missing record and a rejected transition are separate outcomes.
Never turn either into a default Guid or a Boolean.
Let unexpected storage faults and caller cancellation propagate to their
technical boundaries.
Map expected errors to HTTP once in the host, using the shared error
mapper in S08.

### P03 · Python — Result Type

Use the shared kernel Result[T] and Error.
Construct known outcomes with Result[T].ok(value) and
Result[T].fail(error).
Check is_err before reading error and is_ok before reading value.
Use Result[None].ok(None) for a successful command without a response.
Let infrastructure exceptions reach the technical error boundary.

## Trade-offs

Explicit outcomes require exhaustive mapping when a new rejection
appears.

## Verification Signals

Pass a successful false value through the adapter.
Verify it is not classified as a failure.
Change the display language and verify the machine code stays stable.

## Anti-Patterns

Catching all exceptions and returning an empty success.
