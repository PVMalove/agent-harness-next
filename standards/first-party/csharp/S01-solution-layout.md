---
id: S01
title: C# — Solution Layout
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S01.cs.txt
    kind: code
implements: [A02]
related: [C06]
---
# C# — Solution Layout

## Scope

A .NET service has several hosts and reusable libraries.

## Implementation Rules

1. Use one project per boundary.
2. Keep build policy in Directory.Build.props and dependency versions in Directory.Packages.props.
3. Reference the domain from application and wire infrastructure only at composition.

## Good Example

[View C# example for S01](references/S01.cs.txt)

## Anti-Pattern

Adding every package to every project through shared build props.

## Verification

Build the solution in a clean checkout. Inspect transitive dependencies and confirm the domain compiles without the web host.
