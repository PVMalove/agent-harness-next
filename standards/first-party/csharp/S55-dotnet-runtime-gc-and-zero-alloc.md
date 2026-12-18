---
id: S55
title: C# — .NET Garbage Collection and Allocation Costs
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S55.cs.txt
    kind: code
implements: [A72, A73]
related: [C06]
---
# C# — .NET Garbage Collection and Allocation Costs

## Scope

A .NET service approaches CPU or memory limits.

## Implementation Rules

1. Profile allocation and GC pauses before changing Server GC or DATAS.
2. Budget managed and native memory against cgroups.
3. Prefer source-generated logging and TagList on measured hot paths.

## Good Example

[View C# example for S55](references/S55.cs.txt)

## Anti-Pattern

Assuming an allocation-free path from source inspection or copying a 0x4B heap percentage without checking native headroom.

## Verification

Collect dotnet-counters and dotnet-trace before and after one change. Compare bytes per operation and p99 with EF command logging at Warning.
