---
id: KC01
title: Keycloak Signing Key Rotation
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [keycloak]
tier: production
maturity: theory-only
evidence: []
related: [A64, DO05]
---
# Keycloak Signing Key Rotation

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Maintain local access token verification during
planned Keycloak realm signing key rotation.

### Related mechanisms

- [A64 · OIDC Token Exchange and Zero Trust](../../A64-oidc-token-exchange-and-zero-trust.md)
- [DO05 · TLS Certificate Rotation](../../devops/DO05-tls-certificate-rotation.md)

## Normative Rules

- Pin the expected issuer and accepted algorithms.
- Publish the successor public key before signing with
  it.
- Retain the previous verification key through the
  valid token overlap.

## Boundary Constraints

A key ID selects a candidate within the trusted issuer
set.

It never authorizes a new key endpoint.

Emergency revocation can shorten the normal overlap.

## Example

```text
GET /realms/shop/.well-known/openid-configuration
GET /realms/shop/protocol/openid-connect/certs
```

Use discovery from the configured issuer.

Cache the trusted JWKS.

Issue a token before rotation and another after the
new key becomes active.

Test both against each verifier.

### Decision table

| Observation | Action |
| --- | --- |
| New trusted signing key | Refresh once and verify |
| Unknown key after refresh | Reject the token |

### Operational response

Coalesce refreshes on an unknown key ID and rate-limit
repeated misses.

Reject unresolved signatures.

Check issuer, audience and expiry on successful
verification.

## Trade-offs

Long caches reduce identity service traffic but delay
convergence.

Prepublication reduces cold refreshes across replicas.

## Verification Signals

Verify forged tokens fail even during endpoint
failure.

After old tokens expire remove the retired public key
and repeat the tests.

### Technical reference

[Keycloak Signing Key Rotation — www.keycloak.org](https://www.keycloak.org/docs/latest/server_admin/)

## Anti-Patterns

Fetching an arbitrary URL supplied by a token header.
