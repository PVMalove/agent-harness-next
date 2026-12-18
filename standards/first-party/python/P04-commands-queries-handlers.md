---
id: P04
title: Python — Commands, Queries and Handlers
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
    path: standards/first-party/python/references/P04.py.txt
    kind: code
implements:
  - A05
related:
  - C06
---
# Python — Commands, Queries and Handlers

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [P08 · FastAPI Adapters](P08-fastapi-adapters.md)
- [P03 · Result Type](P03-result-type.md)
- [P06 · Unit of Work with SQLAlchemy](P06-unit-of-work-sqlalchemy.md)
- [A05 · Local CQRS](../architecture/A05-cqrs-local.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

An API translates a request into a local operation.

## Implementation Rules

1. Keep each command and its handler together under
   core/application/commands.
2. Put read operations under queries.
3. Convert request data using to_command or to_query and inject the
   actor from authenticated context.
4. A handler exposes execute and returns a typed Result.
5. Use a unit of work for changes and a read port for queries.

## Good Example

The create-product endpoint constructs a command with an authenticated
actor.
The handler returns Result[ProductView].
The HTTP adapter maps success to the creation response through
match_created.
A list query returns a Page and uses match_page.

[View Python example for P04](references/P04.py.txt)

### Read after a write

#### Arrange

Create an order and retain the ID and revision returned by the
command.
Hold the projector one revision behind.

#### Exercise the boundary

Query the detail view immediately.
Select the documented strict path or expose the older revision under
the agreed lag policy.

#### Inspect the outcome

Resume projection and compare the view with the committed order.
A query must never repair the order by dispatching the command again.

### A05 · Local CQRS

A deactivation command returns an operation ID.
A status query accepts that ID and returns the current view.
Neither operation needs a broker or a mediator for local dispatch.

Trace the query dependency graph.
Reject an import of a write repository, commit path or outbox
publisher in the read path.

### Review against A05

Separate write and read contracts inside the owning service before
considering separate databases.
Name each operation after its business effect or view.

A separate read database needs a lag policy and a rebuild procedure.

### Regression check

Call the handler directly with Reserve.
Execute the query twice under read-only permissions.

## Anti-Pattern

Passing a FastAPI Request into the handler and dispatching on its
method.

## Verification

Call execute without a web server.
Assert query modules cannot import write ports.
Run both paths through a test client to check the creation status,
cursor and error representation.
