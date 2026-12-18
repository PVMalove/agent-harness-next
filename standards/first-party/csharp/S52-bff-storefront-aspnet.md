---
id: S52
title: C# — ASP.NET Core Storefront BFF
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S52.cs.txt
    kind: code
implements: [A61]
related: [C06]
---
# C# — ASP.NET Core Storefront BFF

## Scope

An ASP.NET Core storefront combines web and native traffic.

## Implementation Rules

1. Protect web sessions with authenticated encryption, unique nonces and CSRF checks.
2. Validate native JWTs separately.
3. Map rich gRPC failures to safe responses and cap retries at 5% per window.

## Good Example

[View C# example for S52](references/S52.cs.txt)

## Anti-Pattern

Giving each downstream call a fresh retry allowance or accepting cookie authentication for a CSRF-sensitive action without a check.

## Verification

Rotate the window at a defined boundary. For 200 original calls verify only 10 retries. Test tampered AES-256-GCM session data and missing CSRF proof.
