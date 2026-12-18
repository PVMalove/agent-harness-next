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

### Filtering before paging

#### Arrange

Insert records for two tenants with equal sort timestamps.
Make the first physical rows belong to the other tenant.

#### Exercise the boundary

Request two pages with an optional status filter.
Inspect where tenant restriction, ordering and the row
limit execute.

#### Inspect the outcome

Concatenate returned IDs and compare with a scoped
reference query.
Short pages can reveal filtering after materialization.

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
