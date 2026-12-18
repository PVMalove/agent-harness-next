---
id: A07
title: HTTP Contract
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A28]
---
# HTTP Contract

## Scope

HTTP clients rely on a stable response shape.

## Normative Rules

1. Return data and meta on success and error on failure for responses with a body.
2. Use 400 for malformed syntax and 422 for invalid fields.

## Boundary Constraints

Map temporary unavailability to 503 with Retry-After when known. Remove internal details from 5xx responses.

## Example

```http
HTTP/1.1 422 Unprocessable Content
Content-Type: application/json

{"error":{"code":"invalid_quantity","field":"quantity"}}
```

## Trade-offs

An envelope simplifies clients but adds overhead and does not apply to a 204 response.

## Verification Signals

Send broken JSON, an invalid quantity and a valid request. Compare status and envelope with the contract.

## Anti-Patterns

Returning HTTP 200 with an embedded failure status.
