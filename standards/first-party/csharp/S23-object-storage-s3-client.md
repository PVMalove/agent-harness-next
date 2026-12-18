---
id: S23
title: C# — S3 Object Storage
audience: [developer, code-review]
languages: [csharp]
technologies: [s3]
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S23.cs.txt
    kind: code
implements: [A25, A29]
related: [C06]
---
# C# — S3 Object Storage

## Scope

A .NET storage port accepts an upload stream.

## Implementation Rules

1. Generate tenant-scoped keys from trusted IDs.
2. Validate content and bound the stream before passing it to the MinIO adapter.
3. Propagate cancellation and retain ownership of caller streams.

## Good Example

[View C# example for S23](references/S23.cs.txt)

## Anti-Pattern

Using the submitted filename as an object path or buffering arbitrary files in a byte array.

## Verification

Test a truncated stream and a canceled upload. Ensure no successful metadata record points to a missing object.
