---
id: S40
title: C# — Load Testing
audience: [developer, code-review]
languages: [csharp]
technologies: [k6]
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S40.cs.txt
    kind: code
implements: [A52]
related: [C06]
---
# C# — Load Testing

## Scope

A k6 run measures an ASP.NET Core release.

## Implementation Rules

1. Collect request percentiles and error rates with CLR allocation, GC pause, thread pool and connection metrics from the same window.
2. Exclude warm-up and label the tested build.

## Good Example

[View C# example for S40](references/S40.cs.txt)

## Anti-Pattern

Comparing a cold debug build to a warmed release or interpreting rejected requests as throughput.

## Verification

Run C17 against the published build. Align a p99 spike with queue depth and GC pause time before assigning a cause.
