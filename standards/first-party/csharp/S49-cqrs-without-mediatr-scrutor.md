---
id: S49
title: C# — Typed CQRS Handlers with Scrutor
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
    path: standards/first-party/csharp/references/S49.cs.txt
    kind: code
implements:
  - A05
  - A13
related:
  - C06
---
# C# — Typed CQRS Handlers with Scrutor

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [S04 · Commands, Queries and Handlers](S04-commands-queries-handlers.md)
- [S08 · ASP.NET Adapters](S08-aspnet-adapters.md)
- [S09 · Dependency Injection with Microsoft.Extensions](S09-di-microsoft-extensions.md)
- [S20 · DTO Validation](S20-dto-validation.md)
- [A05 · Local CQRS](../architecture/A05-cqrs-local.md)
- [A13 · Dependency Injection](../architecture/A13-dependency-injection.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

A .NET service registers handlers without MediatR.

## Implementation Rules

1. In Application/Inject.cs, scan the application assembly for
   `IValidator<T>` implementations. Register stateless validators once as
   singletons. Do not scan transport assemblies for use cases.
2. Register each closed ICommandHandler<TCommand, TResponse> and
   IQueryHandler<TQuery, TResponse> explicitly as transient. Keep a
   single concrete implementation for each pair.
3. Use Scrutor to decorate the registered service with validation first,
   metrics second and logging last. Each new decorator wraps the
   previous registration. Do not reverse registration order to match
   request order.
4. Keep request binding in the host. Use BindAsync for the authenticated
   actor when the host defines that binder. Reuse the bound value and
   avoid reparsing the body. Measure allocations before claiming an
   allocation-free path.
5. Use a typed handler directly. MediatR behavior in S31 applies only to
   services that already selected that library.

## Good Example

At execution, logging sees the whole request.
Metrics times the validation and the handler.
Validation can return a typed failure without calling the store.
For a query, use the corresponding query decorators with the same
ordering.

[Register the deactivation pipeline](references/S49.cs.txt)

### Closed handler registration

#### Arrange

Choose a command that returns a value, a command without a
payload and a query.
Resolve each closed interface from a new service scope after
the application registration method runs.

#### Exercise the boundary

Record decorator entry and exit around each concrete handler.
Feed invalid input to the value command and throw from a test
port on a separate valid call.

#### Inspect the outcome

The validation rejection must stop before the port.
The exception must unwind through the registered outer layers
once.
Check that assembly scanning did not discover decorators as
additional concrete handlers.

### A05 · Local CQRS

A deactivation command returns an operation ID.
A status query accepts that ID and returns the current view.
Neither operation needs a broker or a mediator for local dispatch.

Trace the query dependency graph.
Reject an import of a write repository, commit path or outbox publisher
in the read path.

### A13 · Dependency Injection

An outbox host needs messaging and storage.
An account administration worker needs the provider client.
Build both dependency graphs without opening a network connection.
Create the producer on first use.

Validate each host independently with its own settings.
Removing the provider secret from the outbox host must not prevent
startup.

## Anti-Pattern

Scanning every loaded assembly and registering decorators again as
ordinary handlers.

## Verification

Resolve the closed service for Reserve and verify metrics wrap
validation and one command invocation.
Benchmark the binder on representative requests.
