---
id: S25
title: C# — OpenTelemetry .NET
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S25.cs.txt
    kind: code
implements: [A31]
related: [C09]
---
# C# — OpenTelemetry .NET

## Scope

An ASP.NET Core host exports OpenTelemetry spans.

## Implementation Rules

1. Set a stable service name per process.
2. Register inbound, outbound and database instrumentation once and exclude metrics scrapes.
3. Keep export failure outside the business result.

## Good Example

[View C# example for S25](references/S25.cs.txt)

## Anti-Pattern

Starting a second provider per HTTP request or exporting a span on every scrape.

## Verification

Issue one HTTP request that queries PostgreSQL and calls a client. Verify parentage, service name and bounded response time with the collector offline.
