---
id: S28
title: C# — ASP.NET Core Health Checks
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S28.cs.txt
    kind: code
implements: [A34]
related: [C09]
---
# C# — ASP.NET Core Health Checks

## Scope

ASP.NET Core distinguishes process health from traffic admission.

## Implementation Rules

1. Tag mandatory IHealthCheck registrations for readiness and assign timeouts.
2. Keep the live endpoint independent of stores.
3. Expose only a minimal response.

## Good Example

[View C# example for S28](references/S28.cs.txt)

## Anti-Pattern

Marking the pod dead whenever the message broker restarts.

## Verification

Disable the broker and confirm /ready returns 503 while /live succeeds. Restore it and verify automatic recovery.
