---
id: A07
title: HTTP Contract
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
  - A28
---
# HTTP Contract

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [C04 · API Contract Examples](../common/C04-api-contract-examples.md)
- [A28 · Boundary Validation and DTOs](A28-boundary-validation-and-dto.md)
- [A51 · HTTP Edge and Gateway](A51-http-edge-and-gateway.md)

HTTP clients rely on a stable response shape.

## Normative Rules

1. Identify the published contract for the host and operation.
2. Separate malformed syntax, invalid fields, authenticated access,
   business conflicts and technical failure.

## Boundary Constraints

The .NET domain mapper maps Validation and Problem to 400.
A FastAPI DTO validation response uses 422.
Do not change a public status to match another language profile.
Use 401 for missing authentication, 403 for forbidden access, 404 for
absence and 409 for conflicting state.

## Example

For a host using the application error envelope, keep the machine code
stable across translations.

```json
{"error":{"code":"invalid_quantity","field":"quantity"}}
```

Use data and meta for a successful representation.
A 204 has no response body.
For dependency unavailability return 503 with Retry-After when the
recovery delay is known.
Never include a stack trace in a 500 response.

### Rejected creation

#### Arrange

Capture a successful creation response and a failure caused by an
invalid field.
Record status, content type and body separately.

#### Exercise the boundary

Repeat with another locale and with an unexpected exception.
Parse the response using the same client code as the original attempt.

#### Inspect the outcome

The field and machine code survive translation.
The exception response exposes a correlation identifier and no
implementation details.

### S08 · C# — ASP.NET Adapters

Put one internal sealed IEndpoint in
`Host.Api/Endpoints/<Feature>/<Operation>/`.
Implement MapEndpoint(IEndpointRouteBuilder app).
Keep route registration and the static request delegate together.
Declare the route, method, authorization policy, rate policy, endpoint
name, tags and documented response types.
Bind route and body data separately from the authenticated actor.
Do not trust an actor ID from JSON.
Resolve the typed application handler and HTTP result mapper from
services.
Build one command or query and pass the request cancellation token to
Handle.
The application decorator runs FluentValidation.
Map failures through the service HTTP result mapper.
Map successes to response records inside `ApiResponse<T>`.
Do not expose a database entity, DomainError object or exception
directly.
For a queued operation return 202 with a Location for the status query.
Use no-store for sensitive account responses.
Return 200 with the current representation for a completed read.

## Trade-offs

An envelope simplifies clients but adds overhead and does not apply to a
204 response.

## Verification Signals

Exercise accepted, rejected and empty responses.
Check a continuation cursor only appears on a paginated result.
A queued operation returns 202 and a status location.

## Anti-Patterns

Returning HTTP 200 with an embedded failure status.
