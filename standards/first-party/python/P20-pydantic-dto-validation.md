---
id: P20
title: Python — Input Validation with Pydantic
audience:
  - developer
  - code-review
languages:
  - python
technologies: []
tier: core
maturity: example
evidence:
  - repo: agent-harness-next
    path: standards/first-party/python/references/P20.py.txt
    kind: code
implements:
  - A28
  - A07
related:
  - C06
---
# Python — Input Validation with Pydantic

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A07 · HTTP Contract](../architecture/A07-http-contract.md)
- [A28 · Boundary Validation and DTOs](../architecture/A28-boundary-validation-and-dto.md)
- [P08 · FastAPI Adapters](P08-fastapi-adapters.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

Pydantic v2 validates external input.

## Implementation Rules

1. Define Pydantic v2 request and response schemas in
   hosts/http_api.
2. Choose strict types and explicit field constraints from the wire
   contract.
3. Map validated data using to_command or to_query.
4. Take actor and tenant from verified dependencies.
5. Keep Pydantic imports out of the domain and application layers.

## Good Example

Translate RequestValidationError locations to public field names.
Preserve code and message and add details entries with field and
issue for field-specific errors.
DTO rejection returns 422.
A domain validation failure after binding uses the documented 400
mapping.

[View Python example for P20](references/P20.py.txt)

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

Separate Pydantic wire aliases from
application field names. Reject extra
identity fields and choose strict
conversion for values where coercion
changes the command.

Pass a string for a numeric identifier and
duplicate the actor in the body. Check
that invalid input never reaches the
handler.

### A07 · HTTP Contract

Translate the validated DTO into a
command with an authenticated actor
supplied by the FastAPI dependency. Do
not pass the request object into
application code.

Submit a conflicting body identity.
Verify the command is rejected before the
repository opens a transaction.

## Anti-Pattern

Reusing an input DTO as a response and exposing write-only fields.

## Verification

Submit a Boolean in a strict integer field, an unexpected property
and several invalid fields.
Check the public names in details and that the store saw no calls.
Repeat with valid syntax and a rejected business transition.
