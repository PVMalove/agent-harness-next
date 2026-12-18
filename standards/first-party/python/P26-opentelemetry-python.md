---
id: P26
title: Python — OpenTelemetry
audience: [developer, code-review]
languages: [python]
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P26.py.txt
    kind: code
implements: [A31]
related: [C09]
---
# Python — OpenTelemetry

## Scope

A Python host exports spans over OTLP.

## Implementation Rules

1. Initialize one TracerProvider per process and instrument each FastAPI, HTTPX and SQLAlchemy instance once.
2. Use a bounded BatchSpanProcessor and flush on shutdown.

## Good Example

[View Python example for P26](references/P26.py.txt)

## Anti-Pattern

Installing instrumentation on each request and exporting spans synchronously.

## Verification

Disconnect the collector. Check request latency stays bounded and restoring export produces one server span per request.
