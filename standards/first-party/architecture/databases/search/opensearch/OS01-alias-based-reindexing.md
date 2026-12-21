---
id: OS01
title: OpenSearch Alias-Based Reindexing
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [opensearch]
tier: production
maturity: theory-only
evidence: []
related: [OS02, T05]
---
# OpenSearch Alias-Based Reindexing

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Replace an OpenSearch read index
without exposing a partially built
generation.

### Related mechanisms

- [OS02 · OpenSearch Shard Sizing](OS02-shard-sizing.md)
- [T05 · OpenSearch Point-in-Time Pagination](../../../technologies/T05-opensearch-point-in-time-pagination.md)

## Normative Rules

- Create the destination with explicit
  mappings.
- Capture an ordered source checkpoint.
- Replay changes including deletes
  before switching readers.

## Boundary Constraints

Alias changes are atomic within one
update request.

They cannot make two independently
updated indexes converge.

## Example

```text
POST /_aliases
{"actions":[{"remove":{"index":"items_v1","alias":"items"}},
{"add":{"index":"items_v2","alias":"items"}}]}
```

Build v2 from a snapshot.

Update one product and delete another
during the copy.

Wait for replay through a known
watermark and refresh before comparing
search results.

### Decision table

| Observation | Action |
| --- | --- |
| Destination behind watermark | Keep reads on the old alias target |
| Cutover response lost | Read back the alias before retrying |

### Operational response

Check the resolved alias after an
uncertain response.

Keep the old generation current
throughout the rollback window.

## Trade-offs

Parallel generations require extra
storage and indexing capacity but
permit a fast reader switch.

## Verification Signals

Query the alias during cutover.

Verify both mutations and compare
tenant filters, ranking and result
counts.

### Technical reference

[OpenSearch Alias-Based Reindexing — docs.opensearch.org](https://docs.opensearch.org/latest/api-reference/alias/aliases-api/)

## Anti-Patterns

Switching back to a stale generation
without replaying the intervening
changes.
