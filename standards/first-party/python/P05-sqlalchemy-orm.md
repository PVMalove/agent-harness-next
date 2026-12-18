---
id: P05
title: Python — Asynchronous SQLAlchemy Mapping
audience: [developer, code-review]
languages: [python]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P05.py.txt
    kind: code
implements: [A08]
related: [C06]
---
# Python — Asynchronous SQLAlchemy Mapping

## Scope

SQLAlchemy maps rows for an asynchronous operation.

## Implementation Rules

1. Use DeclarativeBase and typed Mapped columns.
2. Scope AsyncSession to one task and map fully loaded rows before returning.
3. Flush changes before using populate_existing.

## Good Example

[View Python example for P05](references/P05.py.txt)

## Anti-Pattern

Sharing one session across asyncio.gather tasks or triggering lazy IO in a serializer.

## Verification

Change a row through another connection and refresh it in a new visible snapshot. Verify that serialization after close runs no SQL.
