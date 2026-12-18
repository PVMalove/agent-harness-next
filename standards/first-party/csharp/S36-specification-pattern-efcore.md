---
id: S36
title: C# — Specifications in EF Core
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
    path: standards/first-party/csharp/references/S36.cs.txt
    kind: code
implements:
  - A42
related:
  - C06
---
# C# — Specifications in EF Core

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A42 · Repository and Specification](../architecture/A42-repository-and-specification.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [S05 · EF Core Persistence](S05-efcore-persistence.md)
- [S06 · Unit of Work with EF Core](S06-unit-of-work-efcore.md)

Multiple EF Core reads share a selection criterion.

## Implementation Rules

1. Build provider-translatable predicates from typed
   criteria.
2. Apply mandatory visibility filters before pagination.
3. Keep ordering deterministic and execute the composed
   query inside the repository.

## Good Example

An active product filter narrows the tenant query.
Append the product ID to the requested sort to keep ties
stable across pages.

[View C# example for S36](references/S36.cs.txt)

### Filtering before paging

#### Arrange

Insert records for two tenants with equal sort
timestamps.
Make the first physical rows belong to the other tenant.

#### Exercise the boundary

Request two pages with an optional status filter.
Inspect where tenant restriction, ordering and the row
limit execute.

#### Inspect the outcome

Concatenate returned IDs and compare with a scoped
reference query.
Short pages can reveal filtering after materialization.

### A42 · Repository and Specification

Use a specification when more than one query needs a
named predicate.
Apply tenant scoping independently of the caller's
filter.
Use a projection port when the caller needs only a read
view.

Run the query on the real provider.
Check null ordering, translation, page limits and
isolation when the caller supplies an empty criterion.

### Review against A42

Start with the aggregate lifecycle rather than a generic
CRUD interface.
Give the aggregate repository only the reads and
mutations required to enforce invariants.

A reusable specification reduces repeated filters but
can hide expensive joins.

### Regression check

Inspect generated SQL and compare results across cutoff
equality, paid invoices and foreign tenants.

## Anti-Pattern

Calling AsEnumerable before applying tenant and
eligibility filters.

## Verification

Use a tenant predicate that excludes every invoice and verify an empty
result. Introduce an expression the provider cannot translate. The query
must fail the test before a developer replaces filtering with an unbounded
in-memory scan.

Inspect generated SQL on the production provider.
Check tenant exclusion, equal sort keys and empty
filters before measuring the query plan.
