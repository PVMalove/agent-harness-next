---
id: VX01
title: pgvector HNSW Graph Indexes
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [postgresql, pgvector]
tier: production
maturity: theory-only
evidence: []
related: [DB07, VX02, DB08]
---
# pgvector HNSW Graph Indexes

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Use an HNSW graph for approximate nearest-neighbor retrieval when
query latency justifies extra memory and construction work.
Start with exact results for a representative query set and a fixed
model version.

### Related mechanisms

- [DB07 · pgvector Recall and Filtered Nearest Neighbors](../DB07-pgvector-recall-and-filtered-nearest-neighbors.md)
- [VX02 · pgvector IVFFlat Lists and Probes](VX02-pgvector-ivfflat-lists-and-probes.md)
- [DB08 · Qdrant Payload Indexes and Embedding Migration](../DB08-qdrant-payload-indexes-and-embedding-migration.md)

## Normative Rules

- Align distance operator, operator class and query ordering.
- Record m and ef_construction with the index build.
- Change ef_search independently per query class.
- Keep tenant and access predicates identical in the exact and
  approximate runs.

## Boundary Constraints

The graph can be built without an initial clustering phase.
Construction speed depends on graph size and available memory.
Approximate traversal may find too few authorized candidates after
filtering.
A high search width cannot repair missing source data.

## Example

```sql
CREATE INDEX passages_hnsw ON passages
USING hnsw (embedding vector_cosine_ops)
WITH (m = 16, ef_construction = 64);
BEGIN;
SET LOCAL hnsw.ef_search = 80;
SELECT id FROM passages WHERE tenant_id = 7
ORDER BY embedding <=> $1 LIMIT 10;
COMMIT;
```

Bind a nonzero query vector with the stored dimension.
The values illustrate a starting configuration.
The local setting expires with the transaction.
Execute the parameterized SELECT on the same connection.
Check the plan for the expected distance scan.

### Diagnostics

Compare hit IDs with an exact scan on a frozen dataset.
Stratify queries by filter selectivity.
Inspect build progress, memory use and insert latency during
concurrent ingestion.
Confirm that zero vectors are handled according to the cosine
indexing contract.

### Operational response

Increase search width within the latency budget before rebuilding.
Consider an exact search on small eligible sets.
Test iterative scans only on an extension release that supports them.
Restore prior session settings after testing.

## Trade-offs

Increasing graph connectivity can improve recall but increases memory
and maintenance work.
More query candidates consume CPU.
Rebuilding an index requires space for the replacement and continued
ingestion.

## Verification Signals

- Measure recall at k, short result sets, p99 latency, build duration
  and resident memory.
- Test fresh inserts and deleted documents.
- Reject any result outside the caller's allowed scope.

### Reference

[pgvector HNSW Graph Indexes — technical documentation](https://github.com/pgvector/pgvector#hnsw)

## Anti-Patterns

- Ordering by a transformed similarity expression and assuming an
  index scan.
- Rebuilding the graph for every query-time tuning adjustment.
