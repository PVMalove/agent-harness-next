---
id: S54
title: C# — MongoDB and OpenSearch Read Models
audience:
  - developer
  - code-review
languages:
  - csharp
technologies:
  - mongodb
  - opensearch
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S54.cs.txt
    kind: code
implements:
  - A65
  - A46
related:
  - C06
---
# C# — MongoDB and OpenSearch Read Models

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [DB05 · MongoDB Causal Sessions and Read Visibility](../architecture/databases/nosql/DB05-mongodb-causal-sessions-and-read-visibility.md)
- [T05 · OpenSearch Point-in-Time Pagination](../architecture/technologies/T05-opensearch-point-in-time-pagination.md)
- [A65 · Polyglot Persistence and NoSQL Search](../architecture/A65-polyglot-persistence-and-nosql-search.md)
- [A46 · Read Models and Query Scaling](../architecture/A46-read-models-and-query-scaling.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

A .NET projection targets MongoDB and OpenSearch.

## Implementation Rules

1. Project committed events into query-specific documents.
2. Use deterministic document IDs and guard updates with source
   versions.
3. Track each projection checkpoint independently.

## Good Example

A search index can fall behind a document view.
Rebuild the index behind a new alias target and catch up to a recorded
source position before switching reads.

[View C# example for S54](references/S54.cs.txt)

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

### A65 · Polyglot Persistence and NoSQL Search

With MongoDB guard majority-confirmed updates by revision and recheck
duplicate-key races.
With OpenSearch populate a new physical index, catch up changes and
switch the read alias atomically.
Return 503 when a required freshness bound cannot be proven.

Replay an older event, race two first inserts and fail midway through
reindex.
Verify no version regression, no mixed alias and no false fresh
response.

### A46 · Read Models and Query Scaling

Consume durable changes by source version.
Record the applied revision and expose lag.
Rebuild against a known source position, catch up live changes and
compare at a common watermark before switching.

Inject duplicate, stale and out-of-order events.
A stale projection cannot overwrite a newer record.
Explain whether a revision gap requires replay or a fresh snapshot.

### Review against A65

Choose one write owner.
Add a document read model for a measured access pattern or a search
index for full-text behavior.
Define the source of replay and required freshness for each view.

Specialized stores improve query shape but require independent recovery
and drift checks.

## Anti-Pattern

Treating every duplicate key as success or switching an alias before the
new index catches up.

## Verification

Replay an older event after a delete.
Verify tombstone handling and compare representative queries across old
and rebuilt indexes.
