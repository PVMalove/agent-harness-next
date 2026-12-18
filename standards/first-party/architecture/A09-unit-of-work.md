---
id: A09
title: Unit of Work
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
    path: standards/first-party/architecture/references/A09.py.txt
    kind: code
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A09.cs.txt
    kind: code
related:
  - A10
---
# Unit of Work

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [SD05 · Idempotent Commands and Ambiguous Commit Results](system-design/SD05-idempotent-commands-and-ambiguous-commit-results.md)
- [A10 · Outbox, Inbox and Idempotency](A10-outbox-inbox-idempotency.md)

A command updates several records in one store.

## Normative Rules

1. Draw the first and last database operation on the request timeline.
2. Assign commit authority to exactly one handler or transactional port.
3. Document disposal on every early return.

## Boundary Constraints

For checkout, read a snapshot, close the read scope, request all quotes
in one call and open a new write scope.
Lock and compare the cart revision.
Persist order, replay key, cart and outbox together.

## Example

[Python](references/A09.py.txt) · [C#](references/A09.cs.txt)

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

### S06 · C# — Unit of Work with EF Core

Put the narrow unit-of-work contract next to its owner.
Expose CommitAsync, RollbackAsync and IAsyncDisposable.
Do not leak IDbTransaction, DbContext or connection ownership to
Application.
Use a service-specific factory for each attempt.
Load the state, run the domain operation, persist accepted changes and
append integration events through the same transaction.
For checkout, read a cart snapshot and release the read transaction.
Fetch one batch of quotes outside the database.
Open the write transaction, lock the cart and compare its revision
before using those quotes.
Persist order, replay key, cart update and delivery intent before the
one commit.
On failure roll back or dispose the incomplete operation.
A post-commit notification cannot substitute for a durable event.

### P06 · Python — Unit of Work with SQLAlchemy

Open SqlAlchemyUnitOfWork with one AsyncSession per attempt.
Track aggregates inside the owning repository or service-specific unit
of work.
Stage events and changes through the same session.
Commit explicitly after successful domain checks.
On exception or uncommitted exit roll back.
Close the session at its owning resource boundary.

## Trade-offs

Short transactions reduce lock time but require a separate delivery
step.

## Verification Signals

Block the quote service and sample active database transactions.
The waiting call must hold no write lock.
Edit the cart during the wait and reject stale quotes.

## Anti-Patterns

Committing inside each repository method.
