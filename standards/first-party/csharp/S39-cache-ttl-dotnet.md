---
id: S39
title: C# — Cache TTL .NET
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S39.cs.txt
    kind: code
implements: [A50, A39]
related: [C06]
---
# C# — Cache TTL .NET

## Scope

Cached DTOs evolve and expire across many .NET replicas.

## Implementation Rules

1. Include tenant, schema version and resource revision in keys.
2. Apply a finite randomized expiry below the freshness ceiling.
3. Limit bypass to reconstructible reads.

## Good Example

[View C# example for S39](references/S39.cs.txt)

## Anti-Pattern

Writing a cache entry without expiry and expecting deployment to remove incompatible values.

## Verification

Inspect Redis TTL after repeated writes. Verify the key changes on schema migration and no lifetime exceeds 60 seconds.
