---
id: A28
title: Boundary Validation and DTOs
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A28.py.txt
    kind: code
related: [A07]
---
# Boundary Validation and DTOs

## Scope

A transport or file supplies values to an application.

## Normative Rules

1. Check syntax, size and allowed fields at entry.
2. Map valid DTOs into application values before invoking the use case.

## Boundary Constraints

The domain must still enforce business invariants for every caller, including background jobs.

## Example

[View Python example for A28](references/A28.py.txt)

## Trade-offs

Separate types repeat fields but isolate wire compatibility from internal changes.

## Verification Signals

Submit a negative amount through HTTP and a message. Neither path may persist it.

## Anti-Patterns

Binding an external payload directly to an entity with administrative fields.
