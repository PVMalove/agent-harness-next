---
id: C01
title: Folder Structure Checklist
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
implements:
  - A02
  - A03
---
# Folder Structure Checklist

## Scope

[N01 · System Design Reading Map](../architecture/navigation/N01-reading-map.md)

- [A02 · Repository Layout](../architecture/A02-repository-layout.md)
- [A03 · Layers and Dependency Rule](../architecture/A03-layers-and-dependency-rule.md)

Audit a new service before adding projects or modules.

## Implementation Rules

1. Locate the owning service, its build entry point and all process
   roles.
2. Map each proposed file to Core, Infrastructure, Hosts or tests.
3. Use the language-specific layout rather than a new shared utilities
   directory.

## Good Example

Start at the owner and follow one request.
The directory name alone does not establish isolation.

| Artifact | Owner | Reject |
| --- | --- | --- |
| User, Email, domain errors | Core/Domain | ORM and HTTP references |
| Deactivation command, validator, handler | Core/Application | Imports from an API host |
| Store interface | Core/Application/Abstractions | A database session in the public signature |
| SQL store, mappings, migrations | Infrastructure | A controller selecting the transaction policy |
| Request binder, endpoint, response mapping | Hosts/Api | An actor ID read from an untrusted request body |
| Delivery loop | Hosts/OutboxWorker | An administrator client for the identity provider |
| Schema changes | Hosts/Migrator | DDL credentials on the API host |
| Invariant tests | Service tests | Booting the API to test a pure value object |
| Cross-service journey | backend/tests | Importing a sibling service implementation |

Apply S01 for exact .NET project names or P01 for Python modules.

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

### A02 · Repository Layout

Operations owns deployment manifests.
A shared library must not import a service.

Build a single service with its declared libraries and without the
source of adjacent services.
Trace a release from the root build target to the service image, chart
and deployment group.
Reject a service-to-service project reference even if the solution
builds.

### A03 · Layers and Dependency Rule

A repository contract can belong to the domain when the aggregate owns
the abstraction.
Application-specific readers and integration ports belong to
Application.
Neither boundary may expose an ORM session, transport DTO or provider
exception as its protocol.
A host must not import a sibling host.
Use the host-neutral telemetry package for non-web processes.

Fail the build if a domain import reaches infrastructure, even through a
barrel module.

## Anti-Pattern

A shared domain directory imports the API entry point for its database
client.

## Verification

Trace both a command and a read from host to port.
Build the inner layers without the hosts.
Reject imports crossing into a sibling service, including through shared
libraries.
