---
id: P32
title: Python — Observability Compose Overlay
audience: [developer, code-review]
languages: [python]
technologies: [docker]
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P32.py.txt
    kind: code
implements: [A35, A36]
related: [C09]
---
# Python — Observability Compose Overlay

## Scope

Compose optionally starts a Python monitoring stack.

## Implementation Rules

1. Use service DNS for the OTLP endpoint and scrape targets.
2. Enable JSON logging in the overlay and register service alerts with Prometheus.

## Good Example

[View Python example for P32](references/P32.py.txt)

## Anti-Pattern

Using localhost for a collector that runs in another container.

## Verification

Start both Compose variants. In the monitored variant inspect prometheus.yml targets and follow a request from Grafana logs to its trace.
