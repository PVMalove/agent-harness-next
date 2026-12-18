---
id: A57
title: Read Replicas
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A57.py.txt
    kind: code
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A57.cs.txt
    kind: code
related:
  - A47
---
# Read Replicas

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [DB05 · MongoDB Causal Sessions and Read Visibility](databases/nosql/DB05-mongodb-causal-sessions-and-read-visibility.md)
- [A47 · Consistency Model](A47-consistency-model.md)

Read replicas serve queries that tolerate delay.

## Normative Rules

1. Classify each query by consistency requirement.
2. Measure replica freshness per shard.
3. Treat missing, stale or failed lag observations as ineligible for a
   bounded-staleness query.

## Boundary Constraints

Send write prerequisites and read-your-write requests to the writer.
Protect primary fallback with a separate concurrency quota and reject
excess requests instead of moving all follower traffic to the primary.

## Example

[Python](references/A57.py.txt) · [C#](references/A57.cs.txt)

### Lagging replica

#### Arrange

Write a record on the primary and retain the commit position.
Pause replay before that position on a test replica.

#### Exercise the boundary

Route a strict lookup and an ordinary list request.
Mark the lag sample unknown and repeat both requests.

#### Inspect the outcome

Record selected destinations and returned versions.
Unknown lag cannot satisfy a freshness guarantee that requires proof of
replay.

### S45 · C# — EF Core Read Replicas

Use separate context factories for primary and replica reads.
Route strict reads to the primary.
Bound fallback traffic when replica lag exceeds the allowed window or
cannot be measured.

### P41 · Python — SQLAlchemy Read Replicas

Build distinct SQLAlchemy engines and session factories for the writer
and follower.
Choose a route before opening a session.
Treat unknown lag as unsafe for bounded reads.
Send mutations and strict reads to the primary and protect fallback with
a quota.

### A47 · Consistency Model

A search result can display delayed availability.
Reservation rechecks the current quantity on the writer.
After accepting a change, expose an operation status or a revision until
the read model catches up.

Pause the projection and submit the same request twice.
Verify that a stale view can never authorize a second debit, reservation
or access grant.

## Trade-offs

Followers increase read capacity but add lag and failover decisions.

## Verification Signals

Stop replication for one shard.
Check another shard remains eligible and measure primary concurrency
during the outage and recovery.

## Anti-Patterns

Making an authorization decision from an arbitrary follower.
