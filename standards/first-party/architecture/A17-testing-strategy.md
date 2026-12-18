---
id: A17
title: Testing Strategy
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A17.py.txt
    kind: code
related: [A03]
---
# Testing Strategy

## Scope

A change affects business logic and a remote adapter.

## Normative Rules

1. Test invariants in memory.
2. Test adapter contracts with real dependencies and keep end-to-end cases for critical flows.

## Boundary Constraints

Structural tests must inspect actual imports or assembly references. Fakes cannot prove database isolation.

## Example

[View Python example for A17](references/A17.py.txt)

## Trade-offs

A small integration suite takes longer per case but catches mapping errors that mocks hide.

## Verification Signals

Introduce a temporary forbidden dependency in a test fixture. The rule must identify its source and target.

## Anti-Patterns

Testing a unique constraint only with an in-memory list.
