---
id: P01
title: Python — Project Layout
audience:
  - developer
  - code-review
languages:
  - python
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P01.py.txt
    kind: code
implements:
  - A02
related:
  - C06
---
# Python — Project Layout

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [P08 · FastAPI Adapters](P08-fastapi-adapters.md)
- [P04 · Commands, Queries and Handlers](P04-commands-queries-handlers.md)
- [P09 · Composition with Dependency Injector](P09-di-dependency-injector.md)
- [A02 · Repository Layout](../architecture/A02-repository-layout.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

A uv workspace builds services and libraries.

## Implementation Rules

1. Give each member a pyproject.toml and a src package.
2. Declare workspace dependencies explicitly and commit the shared
   lockfile.

## Good Example

Use the distribution name in pyproject.toml.
Import the packages directly below src/.
Keep service-private code out of the workspace libraries.

```text
backend/
  pyproject.toml
  uv.lock
  libs/
    kernel-domain/src/kernel_domain/
    kernel-platform/src/kernel_platform/
    persistence-postgres/src/persistence_postgres/
    messaging-rabbitmq/src/messaging_rabbitmq/
    observability-core/src/observability_core/
    observability/src/observability/
  services/
    catalog-service/
      pyproject.toml
      Dockerfile
      src/
        core/
          domain/
          application/
            commands/create_product.py
            queries/get_product.py
            ports.py
        infrastructure/
          db/alembic/versions/
          read_model/
          search/
          settings.py
        hosts/
          http_api/endpoints/products.py
          grpc_api.py
      tests/
  tests/
```

[Check workspace members and source roots](references/P01.py.txt)

### Introducing a new worker

#### Arrange

Locate the process that currently polls an outbox and the infrastructure
component that claims rows.

#### Exercise the boundary

Move scheduling and shutdown into a dedicated host.
Leave the claim protocol with the persistence adapter and remove the old
registration.

#### Inspect the outcome

Start the API without broker credentials.
Inspect the worker image for its own entry point and verify that the API
no longer polls.

## Anti-Pattern

Mutating sys.path in a host to import another service’s source tree.

## Verification

Run uv sync --locked and import the installed module outside the
repository.
Check a missing library declaration fails in isolation.
