---
id: P08
title: Python — FastAPI Adapters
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
    path: standards/first-party/python/references/P08.py.txt
    kind: code
implements:
  - A07
related:
  - C06
---
# Python — FastAPI Adapters

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [P20 · Input Validation with Pydantic](P20-pydantic-dto-validation.md)
- [P04 · Commands, Queries and Handlers](P04-commands-queries-handlers.md)
- [P03 · Result Type](P03-result-type.md)
- [P09 · Composition with Dependency Injector](P09-di-dependency-injector.md)
- [A07 · HTTP Contract](../architecture/A07-http-contract.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

FastAPI receives an HTTP request.

## Implementation Rules

1. Build the APIRouter in hosts/http_api/endpoints.
2. Declare the response model, status and authentication
   dependency.
3. Bind schemas at the HTTP boundary and resolve the specific
   handler through the host container.
4. Pass authenticated actor data into the mapping method.
5. Call execute once and delegate response selection to the shared
   result helper.

## Good Example

For a create operation, inject the required authorization
dependency and CreateProductCommandHandler.
Map a validated request to an application command.
Return the created representation through match_created.
Keep request context and response models out of core.

[View Python example for P08](references/P08.py.txt)

### Rejected creation

#### Arrange

Capture a successful creation response and a failure caused by an
invalid field.
Record status, content type and body separately.

#### Exercise the boundary

Repeat with another locale and with an unexpected exception.
Parse the response using the same client code as the original
attempt.

#### Inspect the outcome

The field and machine code survive translation.
The exception response exposes a correlation identifier and no
implementation details.

### A07 · HTTP Contract

The .NET domain mapper maps Validation and Problem to 400.
A FastAPI DTO validation response uses 422.
Do not change a public status to match another language profile.
Use 401 for missing authentication, 403 for forbidden access, 404
for absence and 409 for conflicting state.

Exercise accepted, rejected and empty responses.
Check a continuation cursor only appears on a paginated result.
A queued operation returns 202 and a status location.

### Review against A07

Identify the published contract for the host and operation.
Separate malformed syntax, invalid fields, authenticated access,
business conflicts and technical failure.

An envelope simplifies clients but adds overhead and does not
apply to a 204 response.

## Anti-Pattern

Returning an exception string from a route as a successful
response.

## Verification

Replace the handler provider in the test container.
Exercise missing credentials, invalid JSON fields, business
rejection and success.
Check for zero handler calls before binding succeeds and no stack
trace on an unexpected exception.
