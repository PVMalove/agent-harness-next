---
id: DB05
title: MongoDB Causal Sessions and Read Visibility
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: [mongodb]
tier: production
maturity: theory-only
evidence: []
related:
  - A47
---
# MongoDB Causal Sessions and Read Visibility

## Scope

[N02 · Technology and Operations Reading Map](../../navigation/N02-reading-map.md)

- [A65 · Polyglot Persistence and NoSQL Search](../../A65-polyglot-persistence-and-nosql-search.md)
- [SD05 · Idempotent Commands and Ambiguous Commit Results](../../system-design/SD05-idempotent-commands-and-ambiguous-commit-results.md)

A user updates a document and immediately reads from
a different replica.
Define whether the next operation must observe the
acknowledged write and how the session conveys that
dependency.

See [A47 · Consistency Model](../../A47-consistency-model.md).

- [MG01 · MongoDB Compound Index Key Order](mongodb/MG01-mongodb-compound-index-key-order.md)
- [MG02 · MongoDB TTL Index Expiration](mongodb/MG02-mongodb-ttl-index-expiration.md)

## Normative Rules

- The application must keep causally related
  operations in an ordered session.
- For the documented durable causal guarantees use
  majority write concern and majority read concern.
- The adapter must propagate the session to each
  operation and bound server selection and execution
  by the caller deadline.

## Boundary Constraints

A causal session establishes ordering for related
operations.
It does not isolate the reader from unrelated
concurrent writes.
Protect conditional edits with a revision predicate.
Keep independently scheduled work out of the same
concurrent session.

## Example

```text
session S: update order 7 where revision = 11
write concern: majority, new revision: 12
session S: read order 7 with majority read concern
required revision: at least 12
```

Check the matched count before using the new
revision.
A zero match can mean the document disappeared or
another writer won.
Resolve the distinction through the application's
error contract and preserve the observed version.

### Failure exercise

Delay replication to a secondary in a test
deployment.
Route the dependent read to that secondary using the
same session and a bounded deadline.
Repeat outside the session as a control.

### Recovery and acceptance

The causal read may wait or fail within budget.
It must not report an earlier version as a confirmed
update.
If the acknowledgement is ambiguous, reconcile by
operation key before resubmitting the write.

## Trade-offs

Stronger acknowledgement and visibility requirements
can increase latency when nodes lag.
A stale-tolerant feed can use a separate read
contract.
Never infer that the same allowance applies to a
confirmation screen.

## Verification Signals

- Record session propagation in a test adapter
  without logging session credentials.
- Check observed revisions across failover, read
  timeouts and competing edits.
- Compare behavior with a document deleted after the
  write.

### Technical reference

[MongoDB Causal Sessions and Read Visibility — source documentation](https://www.mongodb.com/docs/manual/core/causal-consistency-read-write-concerns/)

## Anti-Patterns

- Opening a fresh unrelated session for every step
  while promising read-your-writes.
- Treating a majority read as exclusive access to the
  document.
