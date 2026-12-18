---
id: A38
title: Feature Organization
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A03]
---
# Feature Organization

## Scope

Feature work repeatedly touches files across layers.

## Normative Rules

1. Choose one layout within a module.
2. Group request, validation and handler by feature when they change together.

## Boundary Constraints

Keep shared domain rules in the domain. Features can use public contracts but cannot import sibling internals.

## Example

```text
orders/cancel/{request,validator,handler}
orders/ship/{request,validator,handler}
orders/domain/order
```

## Trade-offs

Vertical slices improve locality but can duplicate small mapping functions.

## Verification Signals

Trace a rename of one command. Unrelated features must retain their public API.

## Anti-Patterns

Creating parallel feature and layer copies of the same handler.
