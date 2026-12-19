---
id: T05
title: OpenSearch Point-in-Time Pagination
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: [opensearch]
tier: highload
maturity: theory-only
evidence: []
related:
  - A66
---
# OpenSearch Point-in-Time Pagination

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [A66 · Keyset Pagination and Batching](../A66-keyset-pagination-and-batching.md)
- [DB07 · pgvector Recall and Filtered Nearest Neighbors](../databases/vector/DB07-pgvector-recall-and-filtered-nearest-neighbors.md)
- [DB08 · Qdrant Payload Indexes and Embedding Migration](../databases/vector/DB08-qdrant-payload-indexes-and-embedding-migration.md)
- [OS01 · OpenSearch Alias-Based Reindexing](../databases/search/opensearch/OS01-alias-based-reindexing.md)

Use a point in time and search_after for deep forward
traversal of a stable search view.
Keep the public cursor independent of internal shard
identifiers and enforce current access on every
request.

## Normative Rules

- The adapter must select a deterministic sort ending
  in a unique sortable field.
- Include the complete returned sort array in the next
  request.
- Bind the cursor to the query, tenant, sort version
  and expiration.
- Give each point in time a bounded lifetime.

## Boundary Constraints

A point in time retains a search view while the
underlying index changes.
It does not freeze authorization.
The service must reject reused cursors under changed
identity and remove hits that are no longer visible.
Do not expose a raw internal cursor as an access token.

## Example

```text
POST /catalog/_search/point_in_time?keep_alive=1m
POST /_search
{"size":20,"pit":{"id":"PIT_ID","keep_alive":"1m"},
 "query":{"term":{"tenant_id":7}},
 "sort":[{"created_ms":"desc"},{"item_key":"asc"}],
 "search_after":[1730000000123,"item-007"]}
```

Open the view with the first request.
Substitute its returned ID and omit search_after for
page one.
Map created_ms as a long and item_key as a unique
keyword with a sortable representation.
Use the last consumed hit as the next boundary.

### Implementation details

Read two pages with identical timestamps while indexing
new records.
Compare with a traversal of the original view.
Exercise an expired view and a changed tenant.
Bound additional fetches when post-filtering removes
many hits.

### Recovery procedure

Close the view when traversal ends.
If the view expires, report an expired cursor and
restart explicitly.
Continuing on a new live view with the old tuple can
skip or repeat records.

## Trade-offs

Stable pagination consumes resources while segments
remain referenced.
Long-lived exports need separate concurrency limits.
A live keyset query may suffice when newly indexed
results can appear between pages.

## Verification Signals

- Track open views, retained storage, rejected cursor
  count and per-page latency.
- Verify stable ordering across shards and no duplicate
  IDs across tied boundaries.
- Confirm the cursor cannot change filters or grant
  access.

### Technical reference

[OpenSearch Point-in-Time Pagination — source documentation](https://docs.opensearch.org/latest/search-plugins/searching-data/paginate/)

## Anti-Patterns

- Using growing from offsets for an unbounded export.
- Reconstructing the next tuple from display fields
  with different precision.
