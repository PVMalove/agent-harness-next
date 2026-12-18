---
id: A37
title: Modular Monolith
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A01]
---
# Modular Monolith

## Scope

Related domains can share one release and process.

## Normative Rules

1. Give each module its own domain, application, infrastructure, presentation and schema.
2. Publish a narrow PublicApi and version integration events.

## Boundary Constraints

Only a module can reference its infrastructure. Keep configuration and migrations within that module.

## Example

```text
Billing.PublicApi <- Orders.Application
Billing.IntegrationEvents -> Orders.Inbox
Billing.Infrastructure -> billing schema only
```

## Trade-offs

Local calls reduce network overhead but share failure and release boundaries.

## Verification Signals

Remove an optional module from composition. Check unrelated modules compile without its persistence types.

## Anti-Patterns

Joining another module’s private tables from a request handler.
