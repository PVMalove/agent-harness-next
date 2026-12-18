---
id: MG01
title: MongoDB Compound Index Key Order
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [mongodb]
tier: production
maturity: theory-only
evidence: []
related: [DB05, MG02, DB06]
---
# MongoDB Compound Index Key Order

## Scope

Optimize a filtered cursor over many documents.
Start with the actual query shape including the tenant
predicate, projection, collation, sort direction and
page limit.
Sample the largest tenant as well as the median one.

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

### Related mechanisms

- [DB05 · MongoDB Causal Sessions and Read Visibility](../DB05-mongodb-causal-sessions-and-read-visibility.md)
- [MG02 · MongoDB TTL Index Expiration](MG02-mongodb-ttl-index-expiration.md)
- [DB06 · DynamoDB Hot Keys and Write Distribution](../DB06-dynamodb-hot-keys-and-write-distribution.md)

## Normative Rules

- Put equality fields before the ordered suffix when the
  target operation needs an indexed sort.
- Include a stable unique final key.
- Compare range-first and sort-first candidates for
  selective ranges.
- Keep index definitions consistent with the stored BSON
  types.

## Boundary Constraints

A compound index supports its prefixes.
An equality bound on preceding fields can let a later
segment serve the sort.
A sort that reverses every direction in a matching
segment can traverse it backward.
Mixed changes require separate analysis.

## Example

```javascript
db.orders.createIndex({tenant: 1, state: 1, ts: -1, _id: -1})
db.orders.find({tenant: 7, state: "ready"}, {_id: 1, ts: 1})
  .sort({ts: -1, _id: -1}).limit(30)
  .explain("executionStats")
```

The fixed prefix selects one ordered slice.
Both projected values occur in the index.
Verify a covered access path in the actual deployment.
A sharded collection may also require the shard key to
cover a query through the router.

### Diagnostics

Compare nReturned with totalKeysExamined and
totalDocsExamined.
Inspect the winning plan for a blocking sort and
document fetch.
Test a sparse tenant and a heavily populated tenant.
Check each shard separately when the query scatters.

### Operational response

If scans remain broad, confirm the filter field types
and collation before adding indexes.
Compare the actual query without the state condition.
Keep the original definition until the replacement has
served the expected shape distribution.

## Trade-offs

Covering common reads consumes memory and adds work for
every indexed field update.
A wider key that benefits one report can evict the
operational working set.

## Verification Signals

- Record examined keys per returned document, write
  latency and index size.
- Verify deterministic order across timestamp ties.
- Repeat the plan check after changing the projection or
  collation.

### Reference

[MongoDB Compound Index Key Order — technical documentation](https://www.mongodb.com/docs/manual/core/indexes/index-types/index-compound/)

## Anti-Patterns

- Assuming a compound index serves every subset equally.
- Inferring that an index-only read occurred from the
  index name alone.
