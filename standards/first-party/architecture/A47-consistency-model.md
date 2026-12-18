---
id: A47
title: Consistency Model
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
  - A11
---
# Consistency Model

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A11 · Concurrency Control](A11-concurrency-control.md)

Different operations tolerate different degrees of staleness.

- [DB05 · MongoDB Causal Sessions and Read Visibility](databases/nosql/DB05-mongodb-causal-sessions-and-read-visibility.md)

## Normative Rules

1. For every operation state what must be current, how old a
   read may be, and what happens during partition or replay.
2. Keep write decisions with the authoritative owner.

## Boundary Constraints

A search result can display delayed availability.
Reservation rechecks the current quantity on the writer.
After accepting a change, expose an operation status or a
revision until the read model catches up.

## Example

```json
{"state":"pending","accepted_revision":19,"visible_revision":17}
```

### Stale confirmation

#### Arrange

Commit an address change and hold back the read model.
Preserve the committed revision in the command response.

#### Exercise the boundary

Request the confirmation and a historical list separately.
Compare the minimum required version for each use case.

#### Inspect the outcome

A strict confirmation reads sufficiently fresh state or
explicitly waits or fails.
The list may serve older data only inside its stated allowance.

### A11 · Concurrency Control

Use a deterministic lock order for a batch.
A queue can skip another worker's locked item.
A balance check cannot treat that locked item as missing.
Use transaction advisory locks only when all writers
participate.

Interleave two transactions at the read boundary.
Verify the loser can distinguish an absent row from a stale
revision and cannot retry with stale inputs.

### Design review

Define consistency per operation.
Serialize contested reservations and set an explicit freshness
bound for browsing.

During a partition, reject writes that cannot prove the
invariant.
Mark pending or stale views visibly.

Delay replication after payment.
Prevent a second charge and display the pending revision.

## Trade-offs

Coordination protects critical state but increases latency even
under healthy conditions.

## Verification Signals

Pause the projection and submit the same request twice.
Verify that a stale view can never authorize a second debit,
reservation or access grant.

## Anti-Patterns

Promising immediate global consistency for every search result.
