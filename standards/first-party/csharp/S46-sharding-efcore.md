---
id: S46
title: C# — Shard Routing with EF Core
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S46.cs.txt
    kind: code
implements: [A58]
related: [C06]
---
# C# — Shard Routing with EF Core

## Scope

An EF Core repository routes durable tenant keys.

## Implementation Rules

1. Specify canonical bytes and a stable hash such as FNV-1a.
2. Map logical buckets through a versioned ownership table.
3. Use database partition routing separately and fence writes during moves.

## Good Example

[View C# example for S46](references/S46.cs.txt)

## Anti-Pattern

Assuming PostgreSQL native hash partitions use the same hash as the application or routing with GetHashCode.

## Verification

Compare fixed vectors across processes. Move a logical bucket and check stale writers cannot commit on the former owner.
