---
id: VX02
title: pgvector IVFFlat Lists and Probes
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [postgresql, pgvector]
tier: production
maturity: theory-only
evidence: []
related: [DB07, VX01, DB08]
---
# pgvector IVFFlat Lists and Probes

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Choose an inverted file index when the dataset contains enough
representative vectors to train clusters and memory consumption
matters.
Establish exact retrieval quality before choosing the number of lists.

### Related mechanisms

- [DB07 · pgvector Recall and Filtered Nearest Neighbors](../DB07-pgvector-recall-and-filtered-nearest-neighbors.md)
- [VX01 · pgvector HNSW Graph Indexes](VX01-pgvector-hnsw-graph-indexes.md)
- [DB08 · Qdrant Payload Indexes and Embedding Migration](../DB08-qdrant-payload-indexes-and-embedding-migration.md)

## Normative Rules

- Load a representative distribution before building the index.
- Use a metric consistent with preprocessing.
- Select a list count for the observed corpus and tune probes on a
  validation set.
- Keep the query distance expression compatible with the index.

## Boundary Constraints

IVFFlat assigns vectors to learned clusters and searches a subset at
query time.
Changing probes affects searches without retraining.
Major shifts in embedding distribution can make the original centroids
less useful.
Mixing model versions corrupts comparisons.

## Example

```sql
CREATE INDEX passages_ivf ON passages
USING ivfflat (embedding vector_l2_ops) WITH (lists = 100);
BEGIN;
SET LOCAL ivfflat.probes = 10;
SELECT id FROM passages WHERE tenant_id = 7
ORDER BY embedding <-> $1 LIMIT 10;
COMMIT;
```

The illustrative query asks for Euclidean neighbors.
Bind the vector through the driver and run all statements in the same
session.
Ten probes examine ten candidate lists, not necessarily one tenth of
the rows because list populations can differ.

### Diagnostics

Compare a sweep of probe counts with the exact baseline.
Inspect the plan each time.
Searching all lists can make a sequential scan cheaper.
Compare recently added documents with older clusters to find
distribution drift.

### Operational response

When recall declines, first distinguish filtering loss from poor
clustering.
Rebuild on representative current data in an isolated candidate index
or collection.
Compare the old and new paths on identical queries before switching
traffic.

## Trade-offs

Fewer probes reduce work but can miss close vectors across cluster
boundaries.
Too many lists for the available training rows can lower quality.
A smaller index may permit more useful cache residency than a graph.

## Verification Signals

- Track recall at k by model and filter class, returned row count, p95
  timing and build resource use.
- Repeat after a major ingestion cycle.
- Confirm exact fallback for small authorized sets.

### Reference

[pgvector IVFFlat Lists and Probes — technical documentation](https://github.com/pgvector/pgvector#ivfflat)

## Anti-Patterns

- Building on an empty collection and trusting the resulting
  partitions.
- Treating the list count as a universal function of the embedding
  dimension.
