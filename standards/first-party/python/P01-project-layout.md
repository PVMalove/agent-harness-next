---
id: P01
title: Python — Project Layout
audience: [developer, code-review]
languages: [python]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P01.py.txt
    kind: code
implements: [A02]
related: [C06]
---
# Python — Project Layout

## Scope

A uv workspace builds services and libraries.

## Implementation Rules

1. Give each member a pyproject.toml and a src package.
2. Declare workspace dependencies explicitly and commit the shared lockfile.

## Good Example

[View Python example for P01](references/P01.py.txt)

## Anti-Pattern

Mutating sys.path in a host to import another service’s source tree.

## Verification

Run uv sync --locked and import the installed module outside the repository. Check a missing library declaration fails in isolation.
