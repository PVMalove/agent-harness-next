---
id: DB07
title: pgvector Recall and Filtered Nearest Neighbors
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: [postgresql, pgvector]
tier: highload
maturity: theory-only
evidence: []
related:
  - A65
---
# pgvector Recall and Filtered Nearest Neighbors

## Scope

[N02 · Technology and Operations Reading Map](../../navigation/N02-reading-map.md)

- [A65 · Polyglot Persistence and NoSQL Search](../../A65-polyglot-persistence-and-nosql-search.md)
- [DB08 · Qdrant Payload Indexes and Embedding Migration](DB08-qdrant-payload-indexes-and-embedding-migration.md)
- [T05 · OpenSearch Point-in-Time Pagination](../../technologies/T05-opensearch-point-in-time-pagination.md)
- [VX01 · pgvector HNSW Graph Indexes](pgvector/VX01-pgvector-hnsw-graph-indexes.md)
- [VX02 · pgvector IVFFlat Lists and Probes](pgvector/VX02-pgvector-ivfflat-lists-and-probes.md)

A PostgreSQL search feature needs approximate
retrieval under selective business filters.
Establish an exact baseline before choosing an index
or trading recall for latency.

## Normative Rules

- The search owner must record model version,
  dimension, normalization and distance metric.
- Match the operator class to the query operator.
- The application must apply access predicates to
  both the exact baseline and the approximate query.
- Compare the same corpus snapshot.

## Boundary Constraints

Approximate scans can visit candidates before
applying filters.
Selective filters can leave fewer than k eligible
hits.
Test exact search on a restricted subset and
iterative scans where supported by the installed
extension.
Never remove authorization filters to recover recall.

## Example

```sql
SELECT id, embedding <=> $1 AS distance
FROM passages WHERE tenant_id = $2
ORDER BY embedding <=> $1 LIMIT 10;
```

Bind the query vector from the same model as the
stored vectors.
The cosine distance operator orders smaller values
first.
For HNSW with cosine distance use vector_cosine_ops.
Verify the actual plan for both comparison runs.

### Failure exercise

Prepare queries with common and rare filters.
Compute an exact top ten on a copy without an
approximate index.
Record eligible IDs and a deterministic tie policy.
Repeat with the candidate index under concurrent
updates.

### Recovery and acceptance

If eight of ten exact IDs appear, recall at ten is
0.8.
For fewer eligible rows divide by the actual baseline
size.
Report empty baselines separately.
Track missing results independently from latency.

| Condition | Choice |
| --- | --- |
| Exact ranking on a small candidate set | Exact scan |
| High recall with more build memory | HNSW |
| Trained lists with adjustable probes | IVFFlat |

## Trade-offs

A wider candidate search improves some recall
failures but costs CPU and memory.
An exact scan can be cheaper for a tiny authorized
subset.
Measure index build time and write cost as well as
online retrieval.

## Verification Signals

- Publish recall by filter selectivity, p95 and p99
  query time, index size and build duration.
- Reject any unauthorized ID.
- Repeat after changing embeddings and keep the
  previous index readable during rollout.

### Technical reference

[pgvector Recall and Filtered Nearest Neighbors — source documentation](https://github.com/pgvector/pgvector)

## Anti-Patterns

- Comparing global approximate neighbors with a
  tenant-specific baseline.
- Mixing vectors from different models because their
  dimensions match.
