---
id: MG04
title: MongoDB Change Stream Resume Tokens
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [mongodb]
tier: production
maturity: theory-only
evidence: []
related: [MG03, T06]
---
# MongoDB Change Stream Resume Tokens

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Restart a MongoDB change stream consumer
without skipping durable projection
updates.

### Related mechanisms

- [MG03 · MongoDB Majority Write Concern](MG03-write-concern-and-majority-commit.md)
- [T06 · PostgreSQL Logical Decoding and CDC Checkpoints](../../../technologies/T06-postgresql-logical-decoding-and-cdc-checkpoints.md)

## Normative Rules

- Store the complete opaque resume
  token.
- Advance it only after processing a
  contiguous prefix.
- Reuse the original pipeline and
  options when resuming.

## Boundary Constraints

A token must still have matching history
in the oplog.

An invalidation event requires special
handling before opening another stream.

## Example

```text
const stream = db.orders.watch([], {
  resumeAfter: savedToken
});
```

Crash after applying a projection update
and before persisting its token.

Reopen with the previous checkpoint.

Reject the duplicate effect by event
identity or source version.

### Decision table

| Observation | Action |
| --- | --- |
| Resume token still valid | Continue with identical options |
| History no longer available | Coordinate a new snapshot |

### Operational response

Compare consumer lag with the oplog
window.

For expired history rebuild from a
coordinated snapshot and capture changes
during the copy.

## Trade-offs

Frequent checkpoints reduce replay
volume but add writes to the consumer
store.

## Verification Signals

Verify that a crash between consecutive
changes preserves both outcomes.

Test collection invalidation separately
with startAfter where supported.

### Technical reference

[MongoDB Change Stream Resume Tokens — www.mongodb.com](https://www.mongodb.com/docs/manual/changeStreams/)

## Anti-Patterns

Reconstructing a resume token from a
wall clock.
