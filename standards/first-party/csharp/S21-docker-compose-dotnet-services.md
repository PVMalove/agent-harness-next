---
id: S21
title: C# — Service Roles in Docker Compose
audience:
  - developer
  - code-review
languages:
  - csharp
technologies:
  - docker
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S21.cs.txt
    kind: code
implements:
  - A26
related:
  - C06
---
# C# — Service Roles in Docker Compose

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A26 · Containerization and Runtime](../architecture/A26-containerization-and-runtime.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [S14 · Service Tests with xUnit](S14-testing-xunit.md)
- [S15 · Quality Gate](S15-quality-gate.md)

One .NET service deploys multiple process roles.

## Implementation Rules

1. Build each role from a named target.
2. Assign a separate command and environment per container.
3. Gate schema consumers on successful migration and keep
   dependency readiness checks explicit.

## Good Example

Start the database, run migration to completion and then start
API and worker replicas.
A failed migration must remain visible after the container
exits.

[View C# example for S21](references/S21.cs.txt)

### Restart with an empty filesystem

#### Arrange

Start a fresh container using the published image and role
configuration.
Complete one operation and retain its ID.

#### Exercise the boundary

Replace the container without copying its writable layer.
Reconnect to the durable stores and query that operation.

#### Inspect the outcome

Check that acknowledged state survives replacement and
transient files can be regenerated without rerunning business
commands.

### A26 · Containerization and Runtime

For each host compare Docker target, Compose service, chart
workload and CI build job.
Use a one-shot migration role.
A process that starts an empty polling loop is not evidence
that the business worker runs.

Run a real job through each worker image.
Check the release values replace mutable image tags and a
non-web worker starts without the web runtime.

### Review against A26

Build explicit runtime targets for API, worker and migration
roles from one service build.
Pin production images and separate build dependencies from
runtime artifacts.

A shared image avoids version skew but may include
dependencies unused by a worker.

### Regression check

Inspect the runtime image for SDK absence.
Start each role separately and verify the API becomes ready
only after bootstrap.

## Anti-Pattern

Starting all hosted services in an API replica and running
schema upgrades on each restart.

## Verification

Render the resolved Compose model with synthetic settings.
Stop the broker and verify which roles can still serve
requests.
