---
id: P29
title: Python — Outbox Trace Context
audience: [developer, code-review]
languages: [python]
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P29.py.txt
    kind: code
implements: [A32]
related: [C09]
---
# Python — Outbox Trace Context

## Scope

An outbox relay resumes tracing after process restart.

## Implementation Rules

1. Serialize W3C trace headers alongside the event.
2. Extract them before publishing and inject the new span context into delivery headers.
3. Start the consume span from those headers.

## Good Example

[View Python example for P29](references/P29.py.txt)

## Anti-Pattern

Persisting the in-memory span object or replacing every carrier with a worker startup context.

## Verification

Restart between staging and publication. Check the trace chain through consume_message and handle a malformed traceparent without losing the event.
