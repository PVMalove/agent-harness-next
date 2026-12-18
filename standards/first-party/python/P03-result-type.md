---
id: P03
title: Python — Result Type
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
    path: standards/first-party/python/references/P03.py.txt
    kind: code
implements:
  - A06
related:
  - C06
---
# Python — Result Type

## Scope

A use case can return an expected rejection.

## Implementation Rules

1. Use the shared kernel Result[T] and Error.
2. Construct known outcomes with Result[T].ok(value) and
   Result[T].fail(error).
3. Check is_err before reading error and is_ok before reading value.
4. Use Result[None].ok(None) for a successful command without a
   response.
5. Let infrastructure exceptions reach the technical error boundary.

## Good Example

A repeated status change can return a successful False when the public
contract allows a no-op.
Mapping that value through a truthiness check would turn success into a
rejection.
Use match_result or the endpoint's specific mapping helper.

[View Python example for P03](references/P03.py.txt)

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

### A06 · Result and Errors

A repeat that the contract defines as idempotent can return the original
ID or a successful unchanged flag.
A conflicting reuse of a key returns a typed rejection.
A lost response leaves the outcome unknown.

Pass a successful false value through the adapter.
Verify it is not classified as a failure.
Change the display language and verify the machine code stays stable.

### Review against A06

Write the outcomes of the use case before selecting HTTP codes.
Distinguish a successful no-op, invalid input, absent resource,
forbidden action, conflicting state and dependency failure.

Explicit outcomes require exhaustive mapping when a new rejection
appears.

### Regression check

Match Ok(0) and Error("order_missing").
Confirm a connection timeout escapes the result mapper.

## Anti-Pattern

Using None for both a missing order and a timed-out query.

## Verification

Test False, zero and None as valid successes.
Verify failure preserves the original error and the invalid accessor
raises.
Simulate a storage timeout and confirm the response is not a business
rejection.
