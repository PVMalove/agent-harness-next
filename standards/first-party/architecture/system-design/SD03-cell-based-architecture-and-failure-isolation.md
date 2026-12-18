---
id: SD03
title: Cell-Based Architecture and Failure Isolation
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: []
tier: highload
maturity: theory-only
evidence: []
related:
  - A43
---
# Cell-Based Architecture and Failure Isolation

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [SD04 · Regional Disaster Recovery and Write Fencing](SD04-regional-disaster-recovery-and-write-fencing.md)
- [DO02 · Canary Analysis and Release Decisions](../devops/DO02-canary-analysis-and-release-decisions.md)

A single deployment or capacity failure can affect
every tenant.
Introduce cells when the required containment boundary
justifies independent routing, storage, deployment and
operational capacity.

See [A43 · Scaling Strategy and Proportionality](../A43-scaling-strategy-and-proportionality.md).

## Normative Rules

- The architect must choose a routing key that keeps an
  operation inside one cell.
- Each cell must have a measured maximum safe workload.
- The router must resolve a stable assignment before
  accepting writes.
- Define a separate control path for placement changes
  and a data path for ordinary requests.

## Boundary Constraints

A cell shares fate with every synchronous dependency
required for its requests.
A global database, identity lookup or routing service
can reconnect otherwise isolated failure domains.
Inventory shared limits and test how existing
assignments behave when placement updates stop.

## Example

```text
tenant 17 -> assignment epoch 8 -> cell A
copy through source position P -> follow changes beyond P
fence old writer -> verify catch-up -> publish epoch 9 for cell B
```

Keep the old placement authoritative while copying.
Stop or fence writes at the old owner and record the
final committed position.
Activate the new owner only after it reaches that
position.
Reject requests carrying a stale ownership epoch.

### Failure exercise

Overload one cell and stop its deployment halfway
through a release.
Measure another cell using real shared dependencies.
Disable the placement control path and send requests
for both existing and previously unseen tenants.

### Recovery and acceptance

Keep known assignments only while their ownership proof
remains valid.
Reject unknown writes rather than guessing a
destination.
To reverse a completed move, reconcile writes accepted
in the new cell and transfer ownership under a fresh
epoch.

## Trade-offs

Small cells limit the number of affected tenants but
increase unused capacity and deployment overhead.
Cross-cell queries require explicit aggregation and
partial failure semantics.
A very large tenant may need its own placement
strategy.

## Verification Signals

- Report error rate, headroom and release revision per
  cell.
- Verify that a failed rollout stops before the next
  cell.
- Test stale routing during migration and compare
  source and destination ledgers for duplicate writes.

### Technical reference

[Cell-Based Architecture and Failure Isolation — source documentation](https://docs.aws.amazon.com/wellarchitected/latest/reducing-scope-of-impact-with-cell-based-architecture/what-is-a-cell-based-architecture.html)

## Anti-Patterns

- Calling separate compute pools independent cells
  while every request still requires the same
  overloaded database.
- Rehashing all tenants whenever capacity is added.
