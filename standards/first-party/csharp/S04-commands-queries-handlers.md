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

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [S03 · Result Type](S03-result-type.md)
- [S06 · Unit of Work with EF Core](S06-unit-of-work-efcore.md)
- [S49 · Typed CQRS Handlers with Scrutor](S49-cqrs-without-mediatr-scrutor.md)
- [A05 · Local CQRS](../architecture/A05-cqrs-local.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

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

### Operation accepted before revocation

#### Arrange

Arrange a target account and a distinct administrator.
Configure the write port to persist a pending operation
and return its identifier.
Leave the external account worker stopped.

#### Exercise the boundary

Execute the command and pass the returned identifier to
the status query.
Start the worker and repeat the query after it commits
the provider outcome.

#### Inspect the outcome

The command returns after persistence.
The first query reports pending.
The next query reflects the durable worker result.
Inspect the port calls to prove that querying status
never schedules another revocation.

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
