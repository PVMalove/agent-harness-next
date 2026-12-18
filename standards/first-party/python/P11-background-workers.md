---
id: P11
title: Python — Background Workers
audience: [developer, code-review]
languages: [python]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P11.py.txt
    kind: code
implements: [A12]
related: [C06]
---
# Python — Background Workers

## Scope

A Python worker processes leased jobs outside the API process.

## Implementation Rules

1. Stop fetching on shutdown.
2. Bound each poll, preserve cancellation and release owned resources in finally.
3. Complete only durable work.

## Good Example

[View Python example for P11](references/P11.py.txt)

## Anti-Pattern

Catching BaseException around the loop and retrying after cancellation.

## Verification

Cancel during processing. Check that the queue closes, the job remains recoverable and no success marker is written.
