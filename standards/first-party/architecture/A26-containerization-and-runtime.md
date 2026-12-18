---
id: A26
title: Containerization and Runtime
audience: [architect, code-review]
languages: [any]
technologies: [docker]
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A34]
---
# Containerization and Runtime

## Scope

A service ships API, worker and migration processes.

## Normative Rules

1. Build a reproducible image and select each role with an explicit entry point.
2. Model dependencies and health checks in Compose.

## Boundary Constraints

Run migrations once under a separate identity. Each long-running role must handle termination.

## Example

```yaml
services:
  api:
    image: orders:release-7
    command: ["orders", "api"]
  worker:
    image: orders:release-7
    command: ["orders", "worker"]
```

## Trade-offs

A shared image avoids version skew but may include dependencies unused by a worker.

## Verification Signals

Start a clean stack, stop a busy worker and verify safe redelivery on restart.

## Anti-Patterns

Running migrations from every replica at startup.
