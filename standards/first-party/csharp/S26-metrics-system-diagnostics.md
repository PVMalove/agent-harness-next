---
id: S26
title: C# — Metrics with System.Diagnostics
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S26.cs.txt
    kind: code
implements: [A33]
related: [C09]
---
# C# — Metrics with System.Diagnostics

## Scope

A host emits System.Diagnostics.Metrics measurements.

## Implementation Rules

1. Keep a long-lived Meter per instrumentation scope.
2. Use route templates, methods and bounded outcomes.
3. Register the meter with the exporter.

## Good Example

[View C# example for S26](references/S26.cs.txt)

## Anti-Pattern

Creating a meter or metric name for each customer.

## Verification

Collect a scrape after many order IDs. Check one histogram family and no IDs, SQL strings or exception messages in dimensions.
