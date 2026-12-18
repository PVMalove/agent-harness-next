---
id: P15
title: Python — Quality Gate
audience: [developer, code-review]
languages: [python]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P15.py.txt
    kind: code
related: [C07]
---
# Python — Quality Gate

## Scope

CI checks a Python workspace.

## Implementation Rules

1. Expose one repeatable check target.
2. Run Ruff lint and format checks, strict mypy and pytest against the locked environment.
3. Preserve nonzero exit codes.

## Good Example

[View Python example for P15](references/P15.py.txt)

## Anti-Pattern

Running a formatter that rewrites CI files and exits successfully without detecting drift.

## Verification

Run make check in a clean environment. Introduce an untyped function in a fixture and verify strict checking stops the gate.
