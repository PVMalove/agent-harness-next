---
id: C16
title: Architecture Guardrails Checklist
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
    path: standards/first-party/common/references/C16.py.txt
    kind: code
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/common/references/C16.cs.txt
    kind: code
implements:
  - A03
  - A13
  - A17
---
# Architecture Guardrails Checklist

## Scope

[N01 · System Design Reading Map](../architecture/navigation/N01-reading-map.md)

- [A03 · Layers and Dependency Rule](../architecture/A03-layers-and-dependency-rule.md)
- [A13 · Dependency Injection](../architecture/A13-dependency-injection.md)
- [A17 · Testing Strategy](../architecture/A17-testing-strategy.md)

Automate a stable dependency rule in the project test suite.

## Implementation Rules

1. Inspect compiled references or parsed imports.
2. Check Domain and Application separately, prevent sibling adapter
   dependencies, isolate workers from web frameworks and validate every
   host graph offline.
3. Inject a time source wherever time influences an outcome.

## Good Example

Block domain-to-infrastructure references and web framework imports in a
queue worker.
Resolve all command handlers and advance a fake clock through expiry.

[Python](references/C16.py.txt) · [C#](references/C16.cs.txt)

### A dependency hidden behind a library

#### Arrange

Create a fixture where a service domain references a
shared utility.
Give that utility a dependency on a host package.
Keep the domain source free of direct host imports.

#### Exercise the boundary

Run the graph check from the service root.
Compare direct edges with the transitive path and
repeat after moving the utility method into a provider
adapter.

#### Inspect the outcome

The first report identifies the entire path through the
utility.
The corrected graph leaves the domain independent of
host packages.
Keep a second permitted fixture so the rule cannot pass
by rejecting every shared library.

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

### A13 · Dependency Injection

An outbox host needs messaging and storage.
An account administration worker needs the provider client.
Build both dependency graphs without opening a network connection.
Create the producer on first use.

Validate each host independently with its own settings.
Removing the provider secret from the outbox host must not prevent
startup.

## Anti-Pattern

Checking directory names alone while a transitive reference imports a
web host.

## Verification

Include one violating fixture and one valid fixture.
Check both direct and resolved dependency graphs.
Make CI print the offending source, target and rule.
Confirm test-only dependencies stay out of production hosts.
