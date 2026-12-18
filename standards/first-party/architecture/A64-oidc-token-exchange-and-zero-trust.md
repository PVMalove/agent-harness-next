---
id: A64
title: OIDC Token Exchange and Zero Trust
audience: [architect, code-review]
languages: [any]
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A14]
---
# OIDC Token Exchange and Zero Trust

## Scope

Services exchange delegated identity across trust boundaries.

## Normative Rules

1. Verify signature, issuer, audience and expiry against trusted JWKS.
2. Exchange a token for the target audience and minimum scope under RFC 8693.

## Boundary Constraints

Bind owner proofs to the operation, expiry and nonce. Separate migration credentials from runtime access.

## Example

```json
{"aud":"inventory","scope":"stock:reserve","exp":1790000000,"sub":"checkout"}
```

## Trade-offs

Local key caches reduce latency but require bounded refresh on rotation.

## Verification Signals

Rotate a signing key, submit a wrong-audience token and replay a consumed owner proof. Reject both invalid requests.

## Anti-Patterns

Forwarding the original bearer token to every downstream service.
