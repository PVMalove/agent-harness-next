---
id: MG03
title: MongoDB Majority Write Concern
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [mongodb]
tier: production
maturity: theory-only
evidence: []
related: [DB05, MG04]
---
# MongoDB Majority Write Concern

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Choose an acknowledgement contract for
writes to a MongoDB replica set during
elections.

### Related mechanisms

- [DB05 · MongoDB Causal Sessions and Read Visibility](../DB05-mongodb-causal-sessions-and-read-visibility.md)
- [MG04 · MongoDB Change Stream Resume Tokens](MG04-change-stream-resume-tokens.md)

## Normative Rules

- Set the write concern on the correct
  operation or transaction.
- Check journaling defaults.
- Retain a stable operation identity
  across ambiguous responses.

## Boundary Constraints

A write concern timeout does not cancel
an accepted write.

Acknowledgement and subsequent read
visibility depend on separate settings.

## Example

```text
db.receipts.insertOne(
  { _id: "checkout-42", total: 17 },
  { writeConcern: { w: "majority", wtimeout: 2000 } }
)
```

In a test replica set delay replication
beyond the timeout.

Keep the original request digest.

Query the receipt after the majority can
advance again.

### Decision table

| Observation | Action |
| --- | --- |
| Majority confirms insertion | Record success |
| Write concern times out | Resolve the original operation ID |

### Operational response

Inspect replication health and write
concern errors.

Compare stored payloads before accepting
a duplicate key as successful replay.

## Trade-offs

Majority acknowledgement increases
latency when replicas lag but reduces
rollback exposure during normal
elections.

## Verification Signals

Trigger a controlled election.

Verify each acknowledged receipt by its
immutable ID and reconcile uncertain
results.

### Technical reference

[MongoDB Majority Write Concern — www.mongodb.com](https://www.mongodb.com/docs/manual/reference/write-concern/)

## Anti-Patterns

Treating every timeout as a failed
insertion.
