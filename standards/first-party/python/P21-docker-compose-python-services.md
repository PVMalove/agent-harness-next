---
id: P21
title: Python — Service Roles in Docker Compose
audience: [developer, code-review]
languages: [python]
technologies: [docker]
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P21.py.txt
    kind: code
implements: [A26]
related: [C06]
---
# Python — Service Roles in Docker Compose

## Scope

Compose starts several Python service roles.

## Implementation Rules

1. Build from a pinned base and uv lock with frozen dependencies.
2. Select API, worker and one-shot bootstrap entry points explicitly.
3. Mount secrets at runtime.

## Good Example

[View Python example for P21](references/P21.py.txt)

## Anti-Pattern

Executing a migration from the import path of every web worker.

## Verification

Build from the lockfile with no developer environment. Verify bootstrap exits once, the API becomes ready and the worker stops cleanly.
