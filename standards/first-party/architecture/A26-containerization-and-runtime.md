---
id: A26
title: Containerization and Runtime
audience:
  - architect
  - code-review
languages:
  - any
technologies:
  - docker
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related:
  - A34
---
# Containerization and Runtime

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A34 · Health and Readiness](A34-health-and-readiness.md)

A service ships API, worker and migration processes.

## Normative Rules

1. Build explicit runtime targets for API, worker and migration roles
   from one service build.
2. Pin production images and separate build dependencies from runtime
   artifacts.

## Boundary Constraints

For each host compare Docker target, Compose service, chart workload and
CI build job.
Use a one-shot migration role.
A process that starts an empty polling loop is not evidence that the
business worker runs.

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

### Restart with an empty filesystem

#### Arrange

Start a fresh container using the published image and role
configuration.
Complete one operation and retain its ID.

#### Exercise the boundary

Replace the container without copying its writable layer.
Reconnect to the durable stores and query that operation.

#### Inspect the outcome

Check that acknowledged state survives replacement and transient files
can be regenerated without rerunning business commands.

### S21 · C# — Service Roles in Docker Compose

Build each role from a named target.
Assign a separate command and environment per container.
Gate schema consumers on successful migration and keep dependency
readiness checks explicit.

### P21 · Python — Service Roles in Docker Compose

Build one service context from the pinned Python runtime and uv lock.
Copy the package inputs required by the workspace before dependency
resolution.
Keep development tools out of the runtime image.
Select API, background worker and one-shot migrator as separate Compose
services with independent commands and credentials.

## Trade-offs

A shared image avoids version skew but may include dependencies unused
by a worker.

## Verification Signals

Fail the migration job in a staging deployment. Confirm that a new API image
cannot receive traffic against the incompatible schema. Restore the previous
digest and verify that it can still read rows written before the failed
migration.

Run a real job through each worker image.
Check the release values replace mutable image tags and a non-web worker
starts without the web runtime.

## Anti-Patterns

Running migrations from every replica at startup.
