---
id: P28
title: Python — SQLAlchemy Database Metrics
audience: [developer, code-review]
languages: [python]
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P28.py.txt
    kind: code
implements: [A33]
related: [C09]
---
# Python — SQLAlchemy Database Metrics

## Scope

An AsyncEngine needs database latency metrics.

## Implementation Rules

1. Register cursor hooks on sync_engine.
2. Measure elapsed time with a monotonic clock and finalize failed executions through handle_error.
3. Keep parameters and query text out of labels.

## Good Example

[View Python example for P28](references/P28.py.txt)

## Anti-Pattern

Keeping the start time in one global variable shared by concurrent queries.

## Verification

Execute one valid and one invalid statement. Check two observations, one error and no statement strings in labels.
