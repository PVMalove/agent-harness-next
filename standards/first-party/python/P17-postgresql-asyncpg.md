---
id: P17
title: Python — PostgreSQL with asyncpg
audience: [developer, code-review]
languages: [python]
technologies: [postgresql]
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P17.py.txt
    kind: code
implements: [A21, A11]
related: [C06]
---
# Python — PostgreSQL with asyncpg

## Scope

An asyncpg-backed repository competes for rows.

## Implementation Rules

1. Create a bounded postgresql+asyncpg pool per process.
2. Set pool and command deadlines and compare versions in writes.
3. Reserve SKIP LOCKED for job claims.

## Good Example

[View Python example for P17](references/P17.py.txt)

## Anti-Pattern

Taking a session advisory lock and returning that connection to the pool without unlocking it.

## Verification

Race two writes under the same version and verify one result is None. When advisory locking is necessary, test transaction-scoped release on rollback.
