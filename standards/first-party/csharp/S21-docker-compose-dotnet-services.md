---
id: S21
title: C# — Service Roles in Docker Compose
audience: [developer, code-review]
languages: [csharp]
technologies: [docker]
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S21.cs.txt
    kind: code
implements: [A26]
related: [C06]
---
# C# — Service Roles in Docker Compose

## Scope

One .NET service deploys multiple process roles.

## Implementation Rules

1. Publish in a separate build stage and copy only runtime artifacts.
2. Pin the base image, select each host explicitly in Compose and give migration credentials only to bootstrap.

## Good Example

[View C# example for S21](references/S21.cs.txt)

## Anti-Pattern

Starting all hosted services in an API replica and running schema upgrades on each restart.

## Verification

Inspect the runtime image for SDK absence. Start each role separately and verify the API becomes ready only after bootstrap.
