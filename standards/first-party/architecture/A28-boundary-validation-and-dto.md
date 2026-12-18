---
id: A28
title: Boundary Validation and DTOs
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
    path: standards/first-party/architecture/references/A28.py.txt
    kind: code
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A28.cs.txt
    kind: code
related:
  - A07
---
# Boundary Validation and DTOs

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A07 · HTTP Contract](A07-http-contract.md)

A transport or file supplies values to an application.

## Normative Rules

1. Separate wire decoding, application validation, authorization and
   aggregate invariants.
2. For each check name the owner and the error contract.

## Boundary Constraints

An endpoint extracts authenticated identity and binds request
values.
Python DTOs map into application inputs.
The .NET profile validates the command in an application decorator.
Both paths preserve domain checks for non-HTTP callers.

## Example

[Python](references/A28.py.txt) · [C#](references/A28.cs.txt)

### Conflicting actor identifiers

#### Arrange

Authenticate as one account and submit a payload naming a different
account as the acting user.

#### Exercise the boundary

Exercise the configured unknown-field policy.
If binding succeeds, inspect the command constructed by the host.

#### Inspect the outcome

Only the authenticated actor may supply authority.
Reject a forbidden target before mutation and preserve field-level
diagnostics for malformed input.

### S20 · C# — DTO Validation

Bind the HTTP representation in Host.Api.
A route constraint checks the identifier format.
The authenticated actor binder supplies the caller ID.
Do not add an actor field to the public request.
Place a sealed `AbstractValidator<TCommand>` beside the command in
`Core/Application/<Feature>/`.
Validate required IDs, lengths and ranges there.
Supply stable error codes and safe descriptions.
Register stateless validators as singletons in the application
assembly.
Resolve them through the validation decorator for HTTP and worker
callers.
Never capture a scoped DbContext in a validator.
Convert validation failures to DomainError through the shared
mapper.
Return immediately before calling the inner handler.
Check the current aggregate state and authorization separately.
Use the host error mapper in S08.
Keep the FluentValidation dependency out of Host.Api.

## Trade-offs

Separate types repeat fields but isolate wire compatibility from
internal changes.

## Verification Signals

Send the same malformed and semantically invalid values through each
supported entry point.
Assert no store call on structural rejection and no committed change
on a domain failure.

## Anti-Patterns

Binding an external payload directly to an entity with
administrative fields.
