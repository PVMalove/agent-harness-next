---
id: S06
title: C# — Unit of Work with EF Core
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
    path: standards/first-party/csharp/references/S06.cs.txt
    kind: code
implements:
  - A09
related:
  - C06
---
# C# — Unit of Work with EF Core

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [S19 · EF Core Outbox and Inbox](S19-outbox-inbox-efcore.md)
- [S04 · Commands, Queries and Handlers](S04-commands-queries-handlers.md)
- [S03 · Result Type](S03-result-type.md)
- [A09 · Unit of Work](../architecture/A09-unit-of-work.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

A command stages persistence and outbox records.

## Implementation Rules

1. Put the narrow unit-of-work contract next to its owner. Expose
   CommitAsync, RollbackAsync and IAsyncDisposable. Do not leak
   IDbTransaction, DbContext or connection ownership to Application.
2. Use a service-specific factory for each attempt. Load the state,
   run the domain operation, persist accepted changes and append
   integration events through the same transaction.
3. For checkout, read a cart snapshot and release the read
   transaction. Fetch one batch of quotes outside the database. Open
   the write transaction, lock the cart and compare its revision
   before using those quotes.
4. Persist order, replay key, cart update and delivery intent before
   the one commit. On failure roll back or dispose the incomplete
   operation. A post-commit notification cannot substitute for a
   durable event.

## Good Example

Scope each replay key to the authorized caller and operation.
Compare original command inputs before requesting quotes and again
under the lock. See [SD05](../architecture/system-design/SD05-idempotent-commands-and-ambiguous-commit-results.md).

After quoting, a concurrent edit can make the cart stale.
Discard stale quotes and return the defined conflict instead of
silently changing the price.

[Separate network work from the atomic write](references/S06.cs.txt)

### Failure between writes

#### Arrange

Prepare a balance change and its audit or outbox row on the same
connection.
Capture both baseline counts.

#### Exercise the boundary

Force an error after the first statement and before commit.
Dispose the failed scope and open another connection.

#### Inspect the outcome

Both counts must match the baseline.
Repeat without the fault and expect both changes to become visible
together.

### A09 · Unit of Work

For checkout, read a snapshot, close the read scope, request all
quotes in one call and open a new write scope.
Lock and compare the cart revision.
Persist order, replay key, cart and outbox together.

Block the quote service and sample active database transactions.
The waiting call must hold no write lock.
Edit the cart during the wait and reject stale quotes.

### Review against A09

Draw the first and last database operation on the request timeline.
Assign commit authority to exactly one handler or transactional
port.
Document disposal on every early return.

Short transactions reduce lock time but require a separate delivery
step.

## Anti-Pattern

Calling SaveChanges inside each repository and publishing before the
final save.

## Verification

Force an outbox constraint violation and read through a new context.
Neither the order nor event may exist.
