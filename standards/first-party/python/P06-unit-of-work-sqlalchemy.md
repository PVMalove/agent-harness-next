---
id: P06
title: Python — Unit of Work with SQLAlchemy
audience:
  - developer
  - code-review
languages:
  - python
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P06.py.txt
    kind: code
implements:
  - A09
related:
  - C06
---
# Python — Unit of Work with SQLAlchemy

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [P19 · SQLAlchemy Outbox and Inbox](P19-outbox-inbox-sqlalchemy.md)
- [P04 · Commands, Queries and Handlers](P04-commands-queries-handlers.md)
- [A09 · Unit of Work](../architecture/A09-unit-of-work.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

A command changes tracked aggregates and stages events.

## Implementation Rules

1. Open SqlAlchemyUnitOfWork with one AsyncSession per attempt.
2. Track aggregates inside the owning repository or service-specific
   unit of work.
3. Stage events and changes through the same session.
4. Commit explicitly after successful domain checks.
5. On exception or uncommitted exit roll back.
6. Close the session at its owning resource boundary.

## Good Example

A generic session wrapper supplies commit and rollback.
Tracking and outbox staging belong to the service integration.
An optional cache invalidator runs after success.
A durable notification must already be staged when commit returns.

[View Python example for P06](references/P06.py.txt)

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

For checkout, read a snapshot, close the read scope, request all quotes
in one call and open a new write scope.
Lock and compare the cart revision.
Persist order, replay key, cart and outbox together.

Block the quote service and sample active database transactions.
The waiting call must hold no write lock.
Edit the cart during the wait and reject stale quotes.

### Review against A09

Draw the first and last database operation on the request timeline.
Assign commit authority to exactly one handler or transactional port.
Document disposal on every early return.

Short transactions reduce lock time but require a separate delivery
step.

### Regression check

Force the outbox insert to fail.
Verify no row changed and no callback ran.
Stop after commit and recover delivery from the outbox.

## Anti-Pattern

Dispatching a remote message from a before_flush listener.

## Verification

Fail after the domain flush and before the outbox flush.
Inspect both tables through a fresh session.
Test a normal early return without commit and a successful operation
followed by notification failure.
