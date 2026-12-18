---
id: A44
title: Stateless Services
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A39]
---
# Stateless Services

## Scope

Any healthy replica can receive the next request.

## Normative Rules

1. Store sessions, dialogue state and durable files outside the process.
2. Rebuild local caches from an authoritative source.

## Boundary Constraints

Local memory may hold disposable hints. A business transition must survive a replica replacement.

## Example

```text
replica A -> persist upload_id and part 1 -> object store
replica B -> read upload_id and append part 2 -> object store
```

## Trade-offs

External storage adds a dependency but permits horizontal scaling without affinity.

## Verification Signals

Start an upload on one replica and complete it on another after terminating the first.

## Anti-Patterns

Relying on sticky sessions to preserve a cart.
