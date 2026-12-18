---
id: C05
title: Vertical Slice Recipe
audience: [architect, developer, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/common/references/C05.py.txt
    kind: code
implements: [A04, A09]
---
# Vertical Slice Recipe

## Scope

A team delivers one observable behavior.

## Implementation Rules

1. Start from a failing invariant test.
2. Add the command and port, implement persistence, then expose the adapter and exercise the full route.

## Good Example

For CancelOrder, reject a shipped order in the aggregate. Commit the cancellation and its event together. Return the registered conflict code for rejection.

[View Python example for C05](references/C05.py.txt)

## Anti-Pattern

Shipping a controller and database column before deciding which states permit cancellation.

## Verification

Run the rejection through both the handler and HTTP. Check that neither changes a shipped order or emits an event.
