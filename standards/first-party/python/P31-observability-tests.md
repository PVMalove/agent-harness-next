---
id: P31
title: Python — Observability Tests
audience: [developer, code-review]
languages: [python]
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P31.py.txt
    kind: code
implements: [A17, A33]
related: [C09]
---
# Python — Observability Tests

## Scope

A test suite checks logs, spans and metrics.

## Implementation Rules

1. Create a fresh registry and in-memory exporter per test.
2. Capture structured log records and check cleanup after errors and cancellation.

## Good Example

[View Python example for P31](references/P31.py.txt)

## Anti-Pattern

Asserting on a process-wide cumulative counter left by previous tests.

## Verification

Repeat the suite in one process. Include concurrent request IDs, redaction, one failed span and a missing-route case.
