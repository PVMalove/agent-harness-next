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

### Read after a write

#### Arrange

Create an order and retain the ID and revision returned by the command.
Hold the projector one revision behind.

#### Exercise the boundary

Query the detail view immediately.
Select the documented strict path or expose the older revision under the
agreed lag policy.

#### Inspect the outcome

Resume projection and compare the view with the committed order.
A query must never repair the order by dispatching the command again.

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
