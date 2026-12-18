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
  - repo: PVMalove/agent-harness-next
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

- [A28 · Boundary Validation and DTOs](../architecture/A28-boundary-validation-and-dto.md)
- [A07 · HTTP Contract](../architecture/A07-http-contract.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [P08 · FastAPI Adapters](P08-fastapi-adapters.md)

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

An endpoint extracts authenticated identity and binds request
values.
Python DTOs map into application inputs.
The .NET profile validates the command in an application decorator.
Both paths preserve domain checks for non-HTTP callers.

Send the same malformed and semantically invalid values through each
supported entry point.
Assert no store call on structural rejection and no committed change
on a domain failure.

### A07 · HTTP Contract

The .NET domain mapper maps Validation and Problem to 400.
A FastAPI DTO validation response uses 422.
Do not change a public status to match another language profile.
Use 401 for missing authentication, 403 for forbidden access, 404
for absence and 409 for conflicting state.

Exercise accepted, rejected and empty responses.
Check a continuation cursor only appears on a paginated result.
A queued operation returns 202 and a status location.

## Anti-Pattern

Reusing an input DTO as a response and exposing write-only fields.

## Verification

Submit a Boolean in a strict integer field, an unexpected property
and several invalid fields.
Check the public names in details and that the store saw no calls.
Repeat with valid syntax and a rejected business transition.
