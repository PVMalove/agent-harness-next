---
id: P21
title: Python — Service Roles in Docker Compose
audience:
  - developer
  - code-review
languages:
  - python
technologies:
  - docker
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P21.py.txt
    kind: code
implements:
  - A26
related:
  - C06
---
# Python — Service Roles in Docker Compose

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A26 · Containerization and Runtime](../architecture/A26-containerization-and-runtime.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [P14 · Service Tests with pytest](P14-testing-pytest.md)
- [P15 · Quality Gate](P15-quality-gate.md)

Compose starts several Python service roles.

## Implementation Rules

1. Build one service context from the pinned Python runtime and uv lock.
2. Copy the package inputs required by the workspace before dependency
   resolution.
3. Keep development tools out of the runtime image.
4. Select API, background worker and one-shot migrator as separate
   Compose services with independent commands and credentials.

## Good Example

Start the database first, apply the schema through the migration role,
then admit traffic after readiness.
A worker must not import the HTTP server simply to construct its own
dependency graph.
Inject secrets at runtime.

[View Python example for P21](references/P21.py.txt)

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

### A26 · Containerization and Runtime

For each host compare Docker target, Compose service, chart workload and
CI build job.
Use a one-shot migration role.
A process that starts an empty polling loop is not evidence that the
business worker runs.

Run a real job through each worker image.
Check the release values replace mutable image tags and a non-web worker
starts without the web runtime.

### Review against A26

Build explicit runtime targets for API, worker and migration roles from
one service build.
Pin production images and separate build dependencies from runtime
artifacts.

A shared image avoids version skew but may include dependencies unused
by a worker.

### Regression check

Build from the lockfile with no developer environment.
Verify bootstrap exits once, the API becomes ready and the worker stops
cleanly.

## Anti-Pattern

Executing a migration from the import path of every web worker.

## Verification

Force the migration process to exit with a nonzero status. Check that
dependent roles stay stopped. Inspect the job output, restore a compatible
migration and rerun it against the partially initialized volume.

Build without a host environment, start the roles on an empty volume and
repeat with existing data.
Confirm the migration exits, the API becomes ready and termination does
not acknowledge uncommitted work.
