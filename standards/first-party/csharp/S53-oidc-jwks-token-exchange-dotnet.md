---
id: S53
title: C# — OIDC, JWKS and Token Exchange
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S53.cs.txt
    kind: code
implements: [A64, A14]
related: [C06]
---
# C# — OIDC, JWKS and Token Exchange

## Scope

A .NET service validates OIDC credentials and delegates access.

## Implementation Rules

1. Use trusted metadata and JWKS with issuer, audience, algorithm and lifetime validation.
2. Exchange tokens for the specific resource.
3. Bind an internal HMAC proof to owner, operation, timestamp and a single-use nonce.

## Good Example

[View C# example for S53](references/S53.cs.txt)

## Anti-Pattern

Selecting a JWKS endpoint from an unverified token or using an owner proof instead of audience validation.

## Verification

Supply signing keys from the configured authority. Rotate a key and reject wrong audience, expired credentials and a repeated HMAC-SHA256 nonce.
