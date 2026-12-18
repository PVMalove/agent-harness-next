---
id: MG02
title: MongoDB TTL Index Expiration
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [mongodb]
tier: production
maturity: theory-only
evidence: []
related: [MG01, DB05, A67]
---
# MongoDB TTL Index Expiration

## Scope

Expire documents automatically after a date or retention
interval.
Use TTL for background reclamation when the application can
enforce its own immediate visibility and access rules.

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

### Related mechanisms

- [MG01 · MongoDB Compound Index Key Order](MG01-mongodb-compound-index-key-order.md)
- [DB05 · MongoDB Causal Sessions and Read Visibility](../DB05-mongodb-causal-sessions-and-read-visibility.md)
- [A67 · Database Maintenance and Retention](../../../A67-database-maintenance-and-retention.md)

## Normative Rules

- Choose a dedicated date field and validate its BSON type at
  ingestion.
- Decide whether it stores the creation instant or the absolute
  expiry time.
- Build a single-field TTL index.
- Limit the initial backlog before enabling retirement on a
  populated collection.

## Boundary Constraints

TTL deletion is asynchronous.
An expired document can remain queryable until the background
process removes it.
Missing or unsuitable date values can leave records
indefinitely.
A compound lookup index cannot also implement TTL cleanup.

## Example

```javascript
db.sessions.createIndex(
  {expiresAt: 1}, {expireAfterSeconds: 0}
)
db.sessions.findOne({
  tenant: 7, sessionId: "s7", expiresAt: {$gt: new Date()}
})
```

The zero interval uses the stored expiry date directly.
Bind identity through the authenticated request and use a
trusted clock.
Add a separate lookup index for tenant and sessionId.
Reject revoked sessions even before their time limit.

### Diagnostics

Insert an expired date, a future date and an invalid date into a
disposable fixture.
Verify the access query rejects expired data before physical
deletion.
Inspect TTL deletion metrics, replication lag and storage
latency during cleanup.

### Operational response

Before shortening retention, estimate the number of newly
eligible documents.
Purge large backlogs in controlled batches.
Correct malformed dates through a reviewed migration.
Restoring a longer interval cannot recover already deleted data.

## Trade-offs

Automatic deletion reduces scheduler complexity but offers
limited timing control.
A large expiry wave generates write and replication load.
A deliberate batch job can better enforce strict resource
limits.

## Verification Signals

- Measure the age of the oldest eligible document, deletion
  throughput and invalid field counts.
- Check primary failover and confirm immediate logical expiry
  independently of cleanup delay.

### Reference

[MongoDB TTL Index Expiration — technical documentation](https://www.mongodb.com/docs/manual/core/index-ttl/)

## Anti-Patterns

- Using physical deletion as the authorization check.
- Storing a date string and assuming the TTL monitor parses it.
