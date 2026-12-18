---
id: A02
title: Repository Layout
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
# Repository Layout

## Scope

Several deployable units share a repository.

## Normative Rules

1. Group each service with its source, tests and migrations.
2. Keep versioned contracts in libraries with named maintainers.

## Boundary Constraints

Operations owns deployment manifests. A shared library must not import a service.

## Example

```text
services/orders/{domain,application,infrastructure,hosts,tests}
libs/order_contracts/
ops/orders/
```

## Trade-offs

Local duplication can cost less than a coordinated release of every client.

## Verification Signals

Build Catalog with its declared libraries and no sibling source directories.

## Anti-Patterns

Putting a service database model in a shared utilities package.
