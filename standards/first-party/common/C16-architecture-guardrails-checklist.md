---
id: C16
title: Architecture Guardrails Checklist
audience: [architect, developer, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/common/references/C16.py.txt
    kind: code
implements: [A03, A13, A17]
---
# Architecture Guardrails Checklist

## Scope

A build enforces architectural boundaries.

## Implementation Rules

1. Inspect compiled references or parsed imports.
2. Verify worker isolation, dependency lifetimes and an injectable time source.

## Good Example

Block domain-to-infrastructure references and web framework imports in a queue worker. Resolve all command handlers and advance a fake clock through expiry.

[View Python example for C16](references/C16.py.txt)

## Anti-Pattern

Checking directory names alone while a transitive reference imports a web host.

## Verification

Add a forbidden reference in a fixture and verify a diagnostic naming both layers. Run a valid fixture to detect false positives.
