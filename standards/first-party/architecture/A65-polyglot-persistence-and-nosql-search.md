---
id: A65
title: Polyglot Persistence and NoSQL Search
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: highload
maturity: reference
evidence:
  - repo: agent-harness-next
    path: issues/834
    kind: spec
related:
  - A46
---
# Polyglot Persistence and NoSQL Search

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A46 · Read Models and Query Scaling](A46-read-models-and-query-scaling.md)
- [DB05 · MongoDB Causal Sessions and Read Visibility](databases/nosql/DB05-mongodb-causal-sessions-and-read-visibility.md)
- [DB06 · DynamoDB Hot Keys and Write Distribution](databases/nosql/DB06-dynamodb-hot-keys-and-write-distribution.md)
- [DB07 · pgvector Recall and Filtered Nearest Neighbors](databases/vector/DB07-pgvector-recall-and-filtered-nearest-neighbors.md)
- [DB08 · Qdrant Payload Indexes and Embedding Migration](databases/vector/DB08-qdrant-payload-indexes-and-embedding-migration.md)
- [T05 · OpenSearch Point-in-Time Pagination](technologies/T05-opensearch-point-in-time-pagination.md)

A service adds document and search stores for specialized reads.

## Normative Rules

1. Choose one write owner.
2. Add a document read model for a measured access pattern or a search
   index for full-text behavior.
3. Define the source of replay and required freshness for each view.

## Boundary Constraints

With MongoDB guard majority-confirmed updates by revision and recheck
duplicate-key races.
With OpenSearch populate a new physical index, catch up changes and
switch the read alias atomically.
Return 503 when a required freshness bound cannot be proven.

## Example

```json
{"actions":[{"remove":{"index":"products_7","alias":"live"}},{"add":{"index":"products_8","alias":"live"}}]}
```

### Deleted document reappears

#### Arrange

Index revision eight and record a deletion at nine.
Hold a duplicate update from revision eight until after deletion.

#### Exercise the boundary

Replay the delayed update while rebuilding a second index.
Inspect how each target preserves deletion ordering.

#### Inspect the outcome

Query both targets before switching the read alias.
Retain a deletion marker or equivalent version evidence for the possible
replay horizon.

### S54 · C# — MongoDB and OpenSearch Read Models

Project committed events into query-specific documents.
Use deterministic document IDs and guard updates with source versions.
Track each projection checkpoint independently.

### C08 · Technology Roles Matrix

Identify the write owner and allowed readers.
State durability, ordering, tenant scope, recovery source and behavior
on outage.
Select a supported existing adapter before adding a second library for
the same capability.

### A46 · Read Models and Query Scaling

Consume durable changes by source version.
Record the applied revision and expose lag.
Rebuild against a known source position, catch up live changes and
compare at a common watermark before switching.

Inject duplicate, stale and out-of-order events.
A stale projection cannot overwrite a newer record.
Explain whether a revision gap requires replay or a fresh snapshot.

| Condition | Choice |
| --- | --- |
| Transactional ownership | PostgreSQL |
| Versioned document view | MongoDB |
| Ranked text retrieval | OpenSearch |

## Trade-offs

Specialized stores improve query shape but require independent recovery
and drift checks.

## Verification Signals

Replay an older event, race two first inserts and fail midway through
reindex.
Verify no version regression, no mixed alias and no false fresh response.

[Catalog evidence, A65](https://github.com/PVMalove/agent-harness-next/issues/834)
Replay an older inventory projection against a newer MongoDB document.

## Anti-Patterns

Writing three stores from one handler and assuming atomic success.
