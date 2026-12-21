---
id: S53
title: C# — OIDC, JWKS and Token Exchange
audience:
  - developer
  - code-review
languages:
  - csharp
technologies: [keycloak]
tier: production
maturity: reference
evidence:
  - repo: agent-harness-next
    path: standards/first-party/csharp/references/S53.cs.txt
    kind: code
implements:
  - A64
  - A14
related:
  - C06
---
# C# — OIDC, JWKS and Token Exchange

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A14 · Service Security](../architecture/A14-service-security.md)
- [A64 · OIDC Token Exchange and Zero Trust](../architecture/A64-oidc-token-exchange-and-zero-trust.md)
- [S08 · ASP.NET Adapters](S08-aspnet-adapters.md)
- [KC01 · Keycloak Signing Key Rotation](../architecture/technologies/keycloak/KC01-signing-key-rotation.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

A .NET service validates OIDC credentials and delegates access.

## Implementation Rules

1. Validate issuer, audience, lifetime and signature before using
   claims.
2. Cache discovery metadata and signing keys through the configured
   authority.
3. Exchange the validated token only for an allowed target audience.

## Good Example

Rotating a signing key may require a bounded metadata refresh.
If the key still cannot be resolved, reject the token before invoking
the downstream service.

[View C# example for S53](references/S53.cs.txt)

### Issuer key rotation

#### Arrange

Start with a cached validation key and a trusted issuer.
Rotate to a new signing key while existing tokens remain in flight.

#### Exercise the boundary

Present a token with the new key ID and a second token naming an unknown
issuer.
Observe discovery and exchange calls.

#### Inspect the outcome

Refresh only trusted metadata within the configured limits.
Reject unresolved credentials before exchange and verify the audience of
the issued token.

### A64 · OIDC Token Exchange and Zero Trust

For delegation exchange credentials for a narrower audience.
Validate the target and authorized party.
For a signed ownership barrier verify the agreed canonical fields,
compare the MAC in constant time and enforce freshness separately.

Rotate keys under concurrent requests.
Reject wrong audience, untrusted issuer, expired delegated access and a
modified barrier.
Check key refresh traffic stays bounded.

### A14 · Service Security

Pin the trusted issuer and accepted audiences in
the .NET validator. For Keycloak rotation, refresh
issuer metadata once on an unknown key and bound
repeated misses.

Present a token for a sibling service. Check
signature success cannot bypass the audience
check.

### Review against A64

Derive the trust boundary from issuer, audience, authorized party and
operation.
Verify signed access tokens locally using a bounded cache of trusted
keys.
Serialize refreshes for unknown keys.

Local key caches reduce latency but require bounded refresh on rotation.

## Anti-Pattern

Selecting a JWKS endpoint from an unverified token or using an owner
proof instead of audience validation.

## Verification

Exercise a wrong audience, expired token and key rotation.
Check that the outbound token is scoped to its recipient and absent from
traces.
