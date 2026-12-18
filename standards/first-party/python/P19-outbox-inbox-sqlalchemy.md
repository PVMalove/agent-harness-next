---
id: P19
title: Python — SQLAlchemy Outbox and Inbox
audience: [developer, code-review]
languages: [python]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P19.py.txt
    kind: code
implements: [A10]
related: [C06]
---
# Python — SQLAlchemy Outbox and Inbox

## Scope

A SQLAlchemy consumer handles a delivered event.

## Implementation Rules

1. Use a composite unique inbox key.
2. Insert the key, local effect and outgoing intent in one transaction and acknowledge after exit.

## Good Example

[View Python example for P19](references/P19.py.txt)

## Anti-Pattern

Checking for an existing ID in a separate transaction before inserting the effect.

## Verification

Deliver one ID concurrently and crash between commit and acknowledgement. Verify one change and one outgoing intent.
