---
id: C07
title: Definition of Done
audience: [architect, developer, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
implements: [A17, A19]
---
# Definition of Done

## Scope

A change is ready for handoff.

## Implementation Rules

1. Record scope, affected contracts, regression coverage, commands and exact candidate revision.
2. Identify rollback steps and checks that did not run.

## Good Example

A migration report lists the old and new reader tests, the backfill checkpoint and the release that can safely drop the column.

```sh
git rev-parse HEAD
git diff --check origin/integration/orders...HEAD
make check
```

## Anti-Pattern

Claiming a green build from a different commit after a last-minute fix.

## Verification

Compare the tested revision with the proposed revision. Re-run affected checks after changes and inspect the final diff for unrelated files.
