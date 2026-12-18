---
id: S29
title: C# — Observability Compose Overlay .NET
audience: [developer, code-review]
languages: [csharp]
technologies: [docker]
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S29.cs.txt
    kind: code
implements: [A35, A36]
related: [C09]
---
# C# — Observability Compose Overlay .NET

## Scope

A .NET service joins the shared monitoring overlay.

## Implementation Rules

1. Read OTEL_SERVICE_NAME and OTEL_EXPORTER_OTLP_ENDPOINT from deployment configuration.
2. Register one scrape endpoint per host and include service alert rules.

## Good Example

[View C# example for S29](references/S29.cs.txt)

## Anti-Pattern

Configuring the collector address as localhost from a separate container or using the same service name for every worker.

## Verification

Check discovery in Prometheus, the OTLP service name and an alert fixture. Start without the overlay and verify local operation.
