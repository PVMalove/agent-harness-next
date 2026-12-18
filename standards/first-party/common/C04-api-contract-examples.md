---
id: C04
title: API Contract Examples
audience:
  - architect
  - developer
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
implements:
  - A07
  - A66
---
# API Contract Examples

## Scope

[N01 · System Design Reading Map](../architecture/navigation/N01-reading-map.md)

- [A07 · HTTP Contract](../architecture/A07-http-contract.md)
- [A66 · Keyset Pagination and Batching](../architecture/A66-keyset-pagination-and-batching.md)

Specify HTTP examples before implementing a new endpoint or changing
a wire contract.

## Implementation Rules

1. Record method, path, authentication, request model and every
   documented outcome.
2. Separate a synchronous representation from an asynchronous
   acceptance.
3. Include the terminal page and invalid cursor case.
4. Follow A07 for each host's status mapping.

## Good Example

A paginated read returns a stable envelope on the first and last
page.

```json
{"data":[{"id":"o7"}],"meta":{"next":"c8"}}
```

```json
{"data":[{"id":"o8"}],"meta":{"next":null}}
```

A request for a long-running operation can return 202.
Location points to a status resource.
Do not return a completed business state until the asynchronous side
effect is confirmed.

```http
HTTP/1.1 202 Accepted
Location: /api/v1/users/72/deactivation-operations/93
Content-Type: application/json

{"data":{"operationId":93,"userId":72,"status":"pending"},"meta":{}}
```

A client branches on the machine code.
Adapt the identifier types and additional error fields to the
published schema.

```json
{"error":{"code":"invalid_limit","field":"limit"}}
```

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

## Anti-Pattern

An empty page changes data from an array to an object and returns an
undocumented 404.

## Verification

Replay the examples against the host.
Check casing, content type, documented status, machine code and null
cursor semantics.
Follow a 202 Location until the workflow terminates.
