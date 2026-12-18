---
id: S13
title: C# — Structured Logging with Serilog
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S13.cs.txt
    kind: code
implements: [A16, A30]
related: [C09]
---
# C# — Structured Logging with Serilog

## Scope

Serilog emits logs from ASP.NET Core and workers.

## Implementation Rules

1. Use structured message templates and a JSON sink.
2. Enrich service, request and active trace fields at emission.
3. Keep identifiers out of template text.

## Good Example

[View C# example for S13](references/S13.cs.txt)

## Anti-Pattern

Interpolating a complete request body into a log message.

## Verification

Capture a test sink and verify the template, redaction and correlation fields for simultaneous requests and background jobs.
