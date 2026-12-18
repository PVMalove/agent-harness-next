---
id: S04
title: C# — Commands, Queries and Handlers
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
    path: standards/first-party/csharp/references/S04.cs.txt
    kind: code
implements:
  - A05
related:
  - C06
---
# C# — Commands, Queries and Handlers

## Scope

A service uses local CQRS.

## Implementation Rules

1. Create a sealed command record implementing `ICommand<TResponse>` in
   the application feature directory. Use ICommand for operations
   without a payload and `IQuery<TView>` for reads.
2. Implement the matching closed handler contract. Return
   `Task<Result<TResponse, DomainError>>` or
   `Task<UnitResult<DomainError>>`. Forward the caller's CancellationToken
   to every asynchronous port.
3. Pass authenticated actor identity separately from the target resource
   ID. The handler accepts application data only. It must not read
   HttpContext or return IResult.
4. Call the write port once. If the port owns the unit of work, wait for
   its committed outcome before invalidating the affected profile cache.
   Do not commit a second transaction in the handler.
5. Register the handler in Application/Inject.cs and apply S49. Use a
   separate query to read operation progress.

## Good Example

A request to deactivate a user starts an operation.
The handler returns its ID, not a claim that the external account has
already been disabled.

```text
RequestDeactivationEndpoint -> RequestDeactivationCommand(UserId, ActorId)
  -> logging -> metrics -> validation -> RequestDeactivationCommandHandler
  -> IIdentityDeactivationStore -> committed operation ID or DomainError
GetDeactivationOperationEndpoint -> GetDeactivationOperationQuery
  -> operation view, without a second deactivation
```

[Implement the command and its application port](references/S04.cs.txt)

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

## Anti-Pattern

Adding a reflection dispatcher and a mediator dependency to call a
single local handler.

## Verification

Resolve the handler through the real container.
Supply a recording store and invalidator.
For an invalid actor, expect zero store calls.
For a business conflict, expect no cache invalidation.
For success, assert that invalidation occurs after the store returns and
that the operation ID reaches the endpoint unchanged.
Execute the status query with read-only credentials.
