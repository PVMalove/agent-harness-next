---
id: A38
title: Feature Organization
audience:
  - architect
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
related:
  - A03
---
# Feature Organization

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A03 · Layers and Dependency Rule](A03-layers-and-dependency-rule.md)

Feature work repeatedly touches files across layers.

## Normative Rules

1. Organize the service by zone first. Group files by operation inside
   the owning project.
2. Keep an endpoint, its request binder and its wire response together
   under the API host. Keep the corresponding command, validator and
   handler together in Application.
3. Put a business rule shared by commands in the aggregate. Put an
   application port shared by handlers in Abstractions. Never use a host
   DTO to share a type between use cases.

## Boundary Constraints

Keep shared domain rules in the domain.
Features can use public contracts but cannot import sibling internals.

## Example

For an account deactivation, use the same operation name at the HTTP and
application boundaries.

```text
src/
  Core/Identity.Application/
    Abstractions/IIdentityDeactivationStore.cs
    Deactivation/
      RequestDeactivationCommand.cs
      RequestDeactivationCommandHandler.cs
      RequestDeactivationCommandValidator.cs
      GetDeactivationOperationQuery.cs
      GetDeactivationOperationQueryHandler.cs
  Hosts/Identity.Host.Api/
    Endpoints/Deactivation/
      RequestDeactivation/RequestDeactivationEndpoint.cs
      GetDeactivationOperation/GetDeactivationOperationEndpoint.cs
  Infrastructure/Identity.Infrastructure/
    ... persistence implementation of IIdentityDeactivationStore
```

In the Python profile use core/application/commands/ and
core/application/queries/ with one module per operation.
Keep HTTP mapping in hosts/http_api/endpoints/.
Do not duplicate the C# project hierarchy as Python packages.

### Adding a second feature

#### Arrange

Find the command, validator, handler and tests for one operation.
Add a related query returning a different view.

#### Exercise the boundary

Keep query-only projections with the query.
Share a value object only when both operations enforce the same
invariant.

#### Inspect the outcome

Review the changed imports.
Deleting the query should leave the command buildable and its validation
tests unchanged.

## Trade-offs

Vertical slices improve locality but can duplicate small mapping
functions.

## Verification Signals

Trace a rename of one command.
Unrelated features must retain their public API.

## Anti-Patterns

Creating parallel feature and layer copies of the same handler.
