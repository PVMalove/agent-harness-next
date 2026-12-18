---
id: P06
title: Python — Unit of Work with SQLAlchemy
audience: [developer, code-review]
languages: [python]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P06.py.txt
    kind: code
implements: [A09]
related: [C06]
---
# Python — Unit of Work with SQLAlchemy

## Scope

A command changes tracked aggregates and stages events.

## Implementation Rules

1. Use one SQLAlchemy transaction per attempt.
2. Track aggregates, flush staged outbox rows with their writes and trigger optional local callbacks only after commit.

## Good Example

[View Python example for P06](references/P06.py.txt)

## Anti-Pattern

Dispatching a remote message from a before_flush listener.

## Verification

Force the outbox insert to fail. Verify no row changed and no callback ran. Stop after commit and recover delivery from the outbox.
