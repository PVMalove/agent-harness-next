---
id: S20
title: C# — DTO Validation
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
    path: standards/first-party/csharp/references/S20.cs.txt
    kind: code
implements:
  - A28
  - A07
related:
  - C06
---
# C# — DTO Validation

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [S08 · ASP.NET Adapters](S08-aspnet-adapters.md)
- [S49 · Typed CQRS Handlers with Scrutor](S49-cqrs-without-mediatr-scrutor.md)
- [S03 · Result Type](S03-result-type.md)
- [A28 · Boundary Validation and DTOs](../architecture/A28-boundary-validation-and-dto.md)
- [A07 · HTTP Contract](../architecture/A07-http-contract.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

A C# transport record enters a command handler.

## Implementation Rules

1. Bind the HTTP representation in Host.Api. A route constraint
   checks the identifier format. The authenticated actor binder
   supplies the caller ID. Do not add an actor field to the public
   request.
2. Place a sealed `AbstractValidator<TCommand>` beside the command in
   `Core/Application/<Feature>/`. Validate required IDs, lengths and
   ranges there. Supply stable error codes and safe descriptions.
3. Register stateless validators as singletons in the application
   assembly. Resolve them through the validation decorator for HTTP
   and worker callers. Never capture a scoped DbContext in a
   validator.
4. Convert validation failures to DomainError through the shared
   mapper. Return immediately before calling the inner handler.
   Check the current aggregate state and authorization separately.
5. Use the host error mapper in S08. Keep the FluentValidation
   dependency out of Host.Api.

## Good Example

A well-formed all-zero Guid can pass the route constraint.
The command validator must reject it.
A real user ID with a disallowed state passes shape validation and
reaches the domain decision.

[Validate actor and target independently](references/S20.cs.txt)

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

### A28 · Boundary Validation and DTOs

An endpoint extracts authenticated identity and binds request
values.
Python DTOs map into application inputs.
The .NET profile validates the command in an application decorator.
Both paths preserve domain checks for non-HTTP callers.

Send the same malformed and semantically invalid values through each
supported entry point.
Assert no store call on structural rejection and no committed change
on a domain failure.

## Anti-Pattern

Allowing a client to set the authenticated tenant or a persistence
status through model binding.

## Verification

Resolve the decorated handler and invoke it without HTTP.
Test an empty actor, an empty target and both missing.
Check the error codes and zero writes.
Verify the API and a background caller receive equivalent
application failures.
Run two valid commands concurrently to expose mutable state in a
singleton validator.
