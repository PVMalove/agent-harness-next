---
id: A46
title: Read Models and Query Scaling
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related:
  - A47
---
# Read Models and Query Scaling

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [DB07 · pgvector Recall and Filtered Nearest Neighbors](databases/vector/DB07-pgvector-recall-and-filtered-nearest-neighbors.md)
- [T04 · ClickHouse MergeTree Layout and Insert Batching](technologies/T04-clickhouse-mergetree-layout-and-insert-batching.md)
- [T05 · OpenSearch Point-in-Time Pagination](technologies/T05-opensearch-point-in-time-pagination.md)
- [A47 · Consistency Model](A47-consistency-model.md)

A measured read bottleneck persists after query and index tuning.

- [DB08 · Qdrant Payload Indexes and Embedding Migration](databases/vector/DB08-qdrant-payload-indexes-and-embedding-migration.md)

## Normative Rules

1. Start with a local projection over the write store.
2. Introduce a separate read model only when measured query cost or a
   distinct search requirement justifies its operations burden.

## Boundary Constraints

Consume durable changes by source version.
Record the applied revision and expose lag.
Rebuild against a known source position, catch up live changes and
compare at a common watermark before switching.

## Example

```sql
INSERT INTO summary (id, revision, total) VALUES (:id, :rev, :total)
ON CONFLICT (id) DO UPDATE SET total = EXCLUDED.total, revision = EXCLUDED.revision
WHERE summary.revision < EXCLUDED.revision;
```

### Projector restart

#### Arrange

Record a source watermark and the corresponding document version.
Stop the projector just after writing the document.

#### Exercise the boundary

Restart from the previous checkpoint and replay the last item before
admitting newer changes.
Include a tombstone in the next batch.

#### Inspect the outcome

Compare projected IDs and revisions with the source through the
watermark.
The checkpoint advances only over fully applied work.

### S54 · C# — MongoDB and OpenSearch Read Models

Project committed events into query-specific documents.
Use deterministic document IDs and guard updates with source versions.
Track each projection checkpoint independently.

### A47 · Consistency Model

A search result can display delayed availability.
Reservation rechecks the current quantity on the writer.
After accepting a change, expose an operation status or a revision until
the read model catches up.

Pause the projection and submit the same request twice.
Verify that a stale view can never authorize a second debit, reservation
or access grant.

### Design review

Project committed events into a query-specific model.
Record a durable watermark and define a rebuild source.

Keep the write model authoritative.
Expose lag and a policy for reads that require the latest revision.

Rebuild a shadow projection under concurrent writes.
Compare counts and revisions at a common watermark.

## Trade-offs

Denormalization accelerates queries but adds storage, replay and drift
detection.

## Verification Signals

Inject duplicate, stale and out-of-order events.
A stale projection cannot overwrite a newer record.
Explain whether a revision gap requires replay or a fresh snapshot.

## Anti-Patterns

Allowing a search index to decide available stock.
