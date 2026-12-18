---
id: S35
title: C# — ASP.NET Core API Versioning
audience:
  - developer
  - code-review
languages:
  - csharp
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S35.cs.txt
    kind: code
implements:
  - A41
related:
  - C06
---
# C# — ASP.NET Core API Versioning

## Scope

An ASP.NET Core API supports two contract generations.

## Implementation Rules

1. Group endpoints by public version.
2. Map version-specific DTOs to the same use case where
   semantics agree.
3. Publish a separate contract for every supported
   version.

## Good Example

A renamed response property remains available to old
clients through their existing mapper.
The new route emits the new name without branching inside
the aggregate.

[View C# example for S35](references/S35.cs.txt)

### Removing a response field

#### Arrange

Save a request and a deserializer from the oldest
supported client.
Mark the field it requires in a compatibility fixture.

#### Exercise the boundary

Deploy the new mapper alongside the previous one and
exercise both routes with the same stored entity.

#### Inspect the outcome

Run the old deserializer on the old route and validate the
new contract separately.
Retire the old mapper only after the support window
closes.

### A41 · API Versioning

A client that ignores unknown response fields can accept
an optional addition.
Renaming a field, changing amount units, tightening input
requirements or changing an error code needs explicit
compatibility handling.

Replay old request and response fixtures, including
pagination and error payloads.
Record calls by version before removing a handler.

### Review against A41

Record the version selector, supported clients,
deprecation window and breaking-change policy.
Keep the old route contract available until callers
migrate.

Parallel versions increase maintenance but allow
independent client upgrades.

### Regression check

Generate each Swagger group.
Compare old client fixtures against version 1 and check
unsupported versions fail explicitly.

## Anti-Pattern

Moving a field from integer to string under the same
supported contract.

## Verification

Compare OpenAPI output and representative payloads for
both versions.
Try an unsupported version and confirm it cannot dispatch
a command.
