---
id: P30
title: Python — Health Endpoints FastAPI
audience: [developer, code-review]
languages: [python]
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P30.py.txt
    kind: code
implements: [A34]
related: [C09]
---
# Python — Health Endpoints FastAPI

## Scope

A FastAPI host exposes probes.

## Implementation Rules

1. Keep liveness independent of the network.
2. Give required database and broker checks a shared readiness deadline and return 503 without details on dependency failure.

## Good Example

[View Python example for P30](references/P30.py.txt)

## Anti-Pattern

Starting expensive migrations as part of a health check.

## Verification

Have adapters translate unavailable dependencies to ConnectionError. Stall each dependency and check the container probe times out after the app responds.
