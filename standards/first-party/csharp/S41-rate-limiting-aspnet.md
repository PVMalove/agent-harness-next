---
id: S41
title: C# — ASP.NET Core Rate Limiting
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S41.cs.txt
    kind: code
implements: [A51]
related: [C06]
---
# C# — ASP.NET Core Rate Limiting

## Scope

ASP.NET Core limits public requests behind a proxy.

## Implementation Rules

1. Configure trusted forwarders explicitly.
2. Apply forwarded headers before rate limiting and routing before endpoint policies.
3. Return 429 ProblemDetails with Retry-After when available.

## Good Example

[View C# example for S41](references/S41.cs.txt)

## Anti-Pattern

Trusting arbitrary X-Forwarded-For values as partition keys or sharing login capacity with health checks.

## Verification

Exceed the login limit behind a known proxy and a direct connection. Verify spoofed values do not change the quota and probes still work.
