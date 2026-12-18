---
id: A41
title: API Versioning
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
# API Versioning

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A07 · HTTP Contract](A07-http-contract.md)

A public HTTP representation changes while old clients remain
active.

## Normative Rules

1. Record the version selector, supported clients, deprecation
   window and breaking-change policy.
2. Keep the old route contract available until callers migrate.

## Boundary Constraints

A client that ignores unknown response fields can accept an
optional addition.
Renaming a field, changing amount units, tightening input
requirements or changing an error code needs explicit
compatibility handling.

## Example

```http
HTTP/1.1 200 OK
Sunset: Thu, 31 Dec 2026 23:59:59 GMT
Link: </v2/orders>; rel="successor-version"
```

### Removing a response field

#### Arrange

Save a request and a deserializer from the oldest supported
client.
Mark the field it requires in a compatibility fixture.

#### Exercise the boundary

Deploy the new mapper alongside the previous one and exercise both
routes with the same stored entity.

#### Inspect the outcome

Run the old deserializer on the old route and validate the new
contract separately.
Retire the old mapper only after the support window closes.

### S35 · C# — ASP.NET Core API Versioning

Group endpoints by public version.
Map version-specific DTOs to the same use case where semantics
agree.
Publish a separate contract for every supported version.

### A07 · HTTP Contract

The .NET domain mapper maps Validation and Problem to 400.
A FastAPI DTO validation response uses 422.
Do not change a public status to match another language profile.
Use 401 for missing authentication, 403 for forbidden access, 404
for absence and 409 for conflicting state.

Exercise accepted, rejected and empty responses.
Check a continuation cursor only appears on a paginated result.
A queued operation returns 202 and a status location.

## Trade-offs

Parallel versions increase maintenance but allow independent
client upgrades.

## Verification Signals

Replay old request and response fixtures, including pagination and
error payloads.
Record calls by version before removing a handler.

## Anti-Patterns

Changing a price from cents to decimal units under the same field
name.
