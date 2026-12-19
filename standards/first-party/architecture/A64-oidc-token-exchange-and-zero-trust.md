---
id: A64
title: OIDC Token Exchange and Zero Trust
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: production
maturity: reference
evidence:
  - repo: agent-harness-next
    path: issues/834
    kind: spec
related:
  - A14
---
# OIDC Token Exchange and Zero Trust

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A14 · Service Security](A14-service-security.md)
- [A61 · BFF and Client Edge](A61-bff-and-client-edge.md)
- [KC01 · Keycloak Signing Key Rotation](technologies/keycloak/KC01-signing-key-rotation.md)

Services exchange delegated identity across trust boundaries.

## Normative Rules

1. Derive the trust boundary from issuer, audience, authorized
   party and operation.
2. Verify signed access tokens locally using a bounded cache of
   trusted keys.
3. Serialize refreshes for unknown keys.

## Boundary Constraints

For delegation exchange credentials for a narrower audience.
Validate the target and authorized party.
For a signed ownership barrier verify the agreed canonical fields,
compare the MAC in constant time and enforce freshness separately.

## Example

```json
{"aud":"inventory","scope":"stock:reserve","exp":1790000000,"sub":"checkout"}
```

### Issuer key rotation

#### Arrange

Start with a cached validation key and a trusted issuer.
Rotate to a new signing key while existing tokens remain in
flight.

#### Exercise the boundary

Present a token with the new key ID and a second token naming an
unknown issuer.
Observe discovery and exchange calls.

#### Inspect the outcome

Refresh only trusted metadata within the configured limits.
Reject unresolved credentials before exchange and verify the
audience of the issued token.

### S53 · C# — OIDC, JWKS and Token Exchange

Validate issuer, audience, lifetime and signature before using
claims.
Cache discovery metadata and signing keys through the configured
authority.
Exchange the validated token only for an allowed target audience.

### A14 · Service Security

Separate browser session validation from delegated service
credentials.
Verify signed tokens locally against trusted issuer keys.
Bind any owner proof to the intended operation and reject replay
under the project's nonce policy.

Test a valid signature with the wrong audience, an absent scope
and a forged actor header.
Reject all before data mutation.

## Trade-offs

Local key caches reduce latency but require bounded refresh on
rotation.

## Verification Signals

Rotate keys under concurrent requests.
Reject wrong audience, untrusted issuer, expired delegated access
and a modified barrier.
Check key refresh traffic stays bounded.

[Catalog evidence, A64](https://github.com/PVMalove/agent-harness-next/issues/834)
Test ownership proof verification independently from token audience validation.

## Anti-Patterns

Forwarding the original bearer token to every downstream service.
