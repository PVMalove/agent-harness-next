---
id: C02
title: Naming and Modules
audience: [architect, developer, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
implements: [A03, A05]
---
# Naming and Modules

## Scope

A feature introduces public names.

## Implementation Rules

1. Name commands with an action and queries by the data they retrieve.
2. Name ports by capability and adapters by implementation.

## Good Example

Place ReserveStock and ReserveStockHandler in reservation. Let StockRepository describe the contract and PostgresStockRepository describe its adapter.

```text
command: ReserveStock
handler: ReserveStockHandler
query: GetAvailableStock
port: StockRepository
adapter: PostgresStockRepository
```

## Anti-Pattern

A Manager in utils accepts a mode flag for both reads and writes.

## Verification

Ask a reviewer to locate the handler and its port from the command name. Check exports for conflicting meanings.
