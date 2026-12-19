---
id: DB08
title: Qdrant Payload Indexes and Embedding Migration
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: [qdrant]
tier: highload
maturity: theory-only
evidence: []
related:
  - A46
---
# Qdrant Payload Indexes and Embedding Migration

## Scope

[N02 · Technology and Operations Reading Map](../../navigation/N02-reading-map.md)

- [A46 · Read Models and Query Scaling](../../A46-read-models-and-query-scaling.md)
- [DB07 · pgvector Recall and Filtered Nearest Neighbors](DB07-pgvector-recall-and-filtered-nearest-neighbors.md)
- [T05 · OpenSearch Point-in-Time Pagination](../../technologies/T05-opensearch-point-in-time-pagination.md)

A vector collection serves several tenants with different
visibility and update rates.
Plan the payload indexes and a reversible migration
before changing the embedding model.

## Normative Rules

- The ingestion service must assign a stable point ID per
  document chunk within a collection.
- It must record source revision, tenant, chunk identity
  and model version.
- The query service must obtain visibility filters from
  trusted context.
- Create typed payload indexes for fields used in
  frequent filters.

## Boundary Constraints

Treat the source document as authoritative.
A vector result is a retrieval candidate.
Check current access before returning protected text,
including when a stale point still carries a previous
access policy.
Keep independent progress for creation, updates and
deletion.

## Example

```text
source revision 81 -> chunk IDs -> encoder v2
collection v2 -> tenant filter -> ranked point IDs
authoritative access check -> permitted excerpts
```

Index an exact tenant identifier as a keyword when it is
a string.
Match the stored payload type to the filter.
Test an empty result, a rare tenant and a broad tenant.
Check filter latency and memory before indexing
additional fields.

### Failure exercise

Build a separate collection for the candidate model.
Save a source watermark and backfill to that point.
Apply subsequent changes in revision order.
Inject a deletion while the historical version is still
being encoded.

### Recovery and acceptance

Reject stale writes that would restore the deleted point.
Shadow queries using the matching encoder for each
collection.
Switch the query encoder and collection together after
catching up.
Preserve the old pair until rollback is safe.

## Trade-offs

A parallel collection consumes additional storage and
encoder capacity.
Reusing an existing collection can mix incompatible
search spaces.
Account for the cost of updating both copies during the
transition.

## Verification Signals

- Check point counts by tenant, source revision coverage,
  stale deletion rate and access violations.
- Measure relevance against reviewed queries as well as
  nearest-neighbor recall.
- Rehearse rollback with a document added during
  migration.

### Technical reference

[Qdrant Payload Indexes and Embedding Migration — source documentation](https://qdrant.tech/documentation/concepts/indexing/)

## Anti-Patterns

- Changing the query encoder before its target collection
  is populated.
- Indexing every payload field or trusting a
  client-supplied tenant filter.
