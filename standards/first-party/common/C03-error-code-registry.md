---
id: C03
title: Error Code Registry
audience: [architect, developer, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
implements: [A06, A07]
---
# Error Code Registry

## Scope

A caller handles a business rejection programmatically.

## Implementation Rules

1. Register a stable snake_case code, owner, meaning, HTTP mapping and recovery action.
2. Preserve the code when display text changes.

## Good Example

Inventory owns stock_exhausted. A 409 response tells the client to refresh available stock before resubmitting.

```yaml
stock_exhausted:
  owner: inventory
  status: 409
  recovery: refresh_stock
```

## Anti-Pattern

The client compares a translated exception message with an English string.

## Verification

Enumerate the registry for duplicates. Change the locale and confirm that the same rejection selects the same recovery.
