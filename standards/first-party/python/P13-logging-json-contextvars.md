---
id: P13
title: Python — JSON Logging with Context Variables
audience: [developer, code-review]
languages: [python]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P13.py.txt
    kind: code
implements: [A16, A30]
related: [C09]
---
# Python — JSON Logging with Context Variables

## Scope

Concurrent Python tasks emit request logs.

## Implementation Rules

1. Configure a JSON formatter once per host.
2. Read correlation values from ContextVar during emission and reset the token on exit.
3. Restrict color formatting to local terminals.

## Good Example

[View Python example for P13](references/P13.py.txt)

## Anti-Pattern

Keeping the current actor in a mutable module dictionary shared by tasks.

## Verification

Interleave two coroutines, parse each line as JSON and verify correct context after nested exceptions.
