---
id: P27
title: Python — FastAPI Metrics with prometheus_client
audience: [developer, code-review]
languages: [python]
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P27.py.txt
    kind: code
implements: [A33]
related: [C09]
---
# Python — FastAPI Metrics with prometheus_client

## Scope

A FastAPI app publishes Prometheus RED signals.

## Implementation Rules

1. Register collectors once per registry.
2. Resolve the route template after routing and collapse unmatched paths into one label.
3. Keep the namespace stable.

## Good Example

[View Python example for P27](references/P27.py.txt)

## Anti-Pattern

Registering one counter per endpoint invocation or using raw URLs as labels.

## Verification

Request two order IDs and many unknown paths. Confirm one order series per status and one unmatched series.
