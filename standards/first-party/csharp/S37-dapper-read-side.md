---
id: S37
title: C# — Read Queries with Dapper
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
    path: standards/first-party/csharp/references/S37.cs.txt
    kind: code
implements:
  - A05
related:
  - C06
---
# C# — Read Queries with Dapper

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A05 · Local CQRS](../architecture/A05-cqrs-local.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [S05 · EF Core Persistence](S05-efcore-persistence.md)
- [S06 · Unit of Work with EF Core](S06-unit-of-work-efcore.md)

A measured read path needs hand-written SQL.

## Implementation Rules

1. Keep query SQL in the read adapter.
2. Bind parameters explicitly and alias projected columns
   to the read record.
3. Pass cancellation through CommandDefinition and dispose
   connections after materialization.

## Good Example

For an order summary select the order number, total and
currency in one query.
An absent order is distinct from an order whose line count
is zero.

[View C# example for S37](references/S37.cs.txt)

### Nullable columns in a summary query

#### Arrange

Insert one order with no associated optional delivery
record and another with a delivery timestamp.
Give both orders equal totals and distinct identifiers.

#### Exercise the boundary

Execute the parameterized projection against the real
database.
Repeat with a nonexistent order ID and a cancelled
command.
Inspect the returned record before HTTP mapping.

#### Inspect the outcome

The missing delivery is a nullable field on an existing
order.
The absent order yields no row.
Cancellation must remain distinguishable from both
cases.
Confirm that the connection returns to its pool after
the exception.

### A05 · Local CQRS

A deactivation command returns an operation ID.
A status query accepts that ID and returns the current
view.
Neither operation needs a broker or a mediator for local
dispatch.

Trace the query dependency graph.
Reject an import of a write repository, commit path or
outbox publisher in the read path.

### Review against A05

Separate write and read contracts inside the owning
service before considering separate databases.
Name each operation after its business effect or view.

A separate read database needs a lag policy and a rebuild
procedure.

### Regression check

Compare latency and result equivalence against EF Core on
the same data.
Run the query with write permissions revoked.

## Anti-Pattern

Interpolating a filter into SQL or executing a state
change inside a query handler.

## Verification

Run the query on an empty result and a row containing
nullable fields.
Compare returned types, precision and query count with the
public response contract.
