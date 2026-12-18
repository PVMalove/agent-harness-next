---
id: S08
title: C# — ASP.NET Adapters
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
    path: standards/first-party/csharp/references/S08.cs.txt
    kind: code
implements:
  - A07
related:
  - C06
---
# C# — ASP.NET Adapters

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [S20 · DTO Validation](S20-dto-validation.md)
- [S04 · Commands, Queries and Handlers](S04-commands-queries-handlers.md)
- [S03 · Result Type](S03-result-type.md)
- [S49 · Typed CQRS Handlers with Scrutor](S49-cqrs-without-mediatr-scrutor.md)
- [A07 · HTTP Contract](../architecture/A07-http-contract.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

ASP.NET Core exposes an application operation.

## Implementation Rules

1. Put one internal sealed IEndpoint in
   `Host.Api/Endpoints/<Feature>/<Operation>/`. Implement
   MapEndpoint(IEndpointRouteBuilder app). Keep route registration and
   the static request delegate together.
2. Declare the route, method, authorization policy, rate policy,
   endpoint name, tags and documented response types. Bind route and
   body data separately from the authenticated actor. Do not trust an
   actor ID from JSON.
3. Resolve the typed application handler and HTTP result mapper from
   services. Build one command or query and pass the request
   cancellation token to Handle. The application decorator runs
   FluentValidation.
4. Map failures through the service HTTP result mapper. Map successes to
   response records inside `ApiResponse<T>`. Do not expose a database
   entity, DomainError object or exception directly.
5. For a queued operation return 202 with a Location for the status
   query. Use no-store for sensitive account responses. Return 200 with
   the current representation for a completed read.

## Good Example

For a deactivation request, the path selects the user and the verified
principal supplies the administrator ID.
The pending response contains an operation ID, not a provider token.

[Map a protected PATCH endpoint and its typed response](references/S08.cs.txt)

| Outcome | Response |
| --- | --- |
| Accepted by the store | 202, Location, data with operation ID, user ID and pending status, meta |
| Domain validation or problem | 400, ErrorResponse |
| Missing authentication or denied access | 401 or 403 from the configured security boundary |
| Missing user or state conflict | 404 or 409, ErrorResponse |
| Exhausted request quota | 429, ProblemDetails and Retry-After when available |
| Unexpected failure | Central exception handling with a safe 500 response |

Use the actual host contract for binding errors.
The Python DTO convention of 422 does not change the .NET domain error
mapping.

### Deactivation with a mismatched actor

#### Arrange

Seed a user and authenticate an administrator with a different ID.
Substitute the command handler with a recorder that returns a known
operation ID.
Start the real route through a loopback host.

#### Exercise the boundary

Send PATCH for the user and inspect the command.
Repeat without the administrator policy, then send an invalid route
GUID.
Capture the response headers and the dispatch count after each
attempt.

#### Inspect the outcome

Only the authorized request with a valid route reaches the handler.
The target matches the route and the actor matches the principal.
Follow the Location header and check that it contains the operation
ID.
Pending work must not produce a completed response.

## Anti-Pattern

Injecting a database context, broker publisher, Keycloak administrator
or command validator into the endpoint.
Declaring a second Handle method on the endpoint, resolving the actor
via IHttpContextAccessor, or reporting deactivation complete when the
operation is pending.

## Verification

Use a loopback HTTP test with the real routes and a substitute store.
Verify that an unauthorized request cannot reach the handler.
Supply different actor and target IDs and inspect the resulting command.
Follow Location with the status query.
Check the response envelope, policy metadata, cache directives and
cancellation propagation.
Test an empty Guid, a malformed route, a missing user, a conflict and an
unavailable store separately.
