---
id: C01
title: Folder Structure Checklist
audience: [architect, developer, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
implements: [A02, A03]
---
# Folder Structure Checklist

## Scope

A new service joins a repository.

## Implementation Rules

1. Keep domain and application independent of hosts.
2. Place adapters, migrations and composition next to their owning service.

## Good Example

In Orders, put Reserve in application, the stock port beside it, the SQL implementation in infrastructure and the route in hosts. Mirror the boundaries in tests.

```text
orders/
  domain/order
  application/reserve
  infrastructure/postgres_stock
  hosts/http
  tests/reserve
```

## Anti-Pattern

A shared domain directory imports the API entry point for its database client.

## Verification

Build the inner layers alone. Enumerate dependencies and reject imports from hosts and peer infrastructure.
