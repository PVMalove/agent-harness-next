---
id: P22
title: Python — Telegram Updates with aiogram
audience: [developer, code-review]
languages: [python]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P22.py.txt
    kind: code
implements: [A29]
related: [C06]
---
# Python — Telegram Updates with aiogram

## Scope

An aiogram adapter receives Telegram updates.

## Implementation Rules

1. Keep transport objects inside the adapter.
2. Deduplicate by bot and update ID within the business transaction.
3. Restrict FSM state to temporary dialogue.

## Good Example

[View Python example for P22](references/P22.py.txt)

## Anti-Pattern

Recording payment status only in a conversation state that expires.

## Verification

Replay the same update twice, then send the same number for a different bot. Expect one command per bot.
