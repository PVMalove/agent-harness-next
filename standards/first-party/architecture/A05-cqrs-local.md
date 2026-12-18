---
id: A05
title: Local CQRS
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
  - A46
---
# Local CQRS

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A06 · Result and Errors](A06-result-and-errors.md)
- [A09 · Unit of Work](A09-unit-of-work.md)
- [A28 · Boundary Validation and DTOs](A28-boundary-validation-and-dto.md)
- [A46 · Read Models and Query Scaling](A46-read-models-and-query-scaling.md)

A service offers both state changes and lookups.

## Normative Rules

1. Separate write and read contracts inside the owning service before
   considering separate databases.
2. Name each operation after its business effect or view.

## Boundary Constraints

A deactivation command returns an operation ID.
A status query accepts that ID and returns the current view.
Neither operation needs a broker or a mediator for local dispatch.

## Example

```sql
-- Read projection only
SELECT id, total_cents FROM orders WHERE customer_id = :customer;
```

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

### S04 · C# — Commands, Queries and Handlers

Create a sealed command record implementing `ICommand<TResponse>` in the
application feature directory.
Use ICommand for operations without a payload and `IQuery<TView>` for
reads.
Implement the matching closed handler contract.
Return `Task<Result<TResponse, DomainError>>` or
`Task<UnitResult<DomainError>>`.
Forward the caller's CancellationToken to every asynchronous port.
Pass authenticated actor identity separately from the target resource
ID.
The handler accepts application data only.
It must not read HttpContext or return IResult.
Call the write port once.
If the port owns the unit of work, wait for its committed outcome before
invalidating the affected profile cache.
Do not commit a second transaction in the handler.
Register the handler in Application/Inject.cs and apply S49.
Use a separate query to read operation progress.

### P04 · Python — Commands, Queries and Handlers

Keep each command and its handler together under
core/application/commands.
Put read operations under queries.
Convert request data using to_command or to_query and inject the actor
from authenticated context.
A handler exposes execute and returns a typed Result.
Use a unit of work for changes and a read port for queries.

## Trade-offs

A separate read database needs a lag policy and a rebuild procedure.

## Verification Signals

Trace the query dependency graph.
Reject an import of a write repository, commit path or outbox publisher
in the read path.

## Anti-Patterns

Adding a universal message dispatcher for two local function calls.
