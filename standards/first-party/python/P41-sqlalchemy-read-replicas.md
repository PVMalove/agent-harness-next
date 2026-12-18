---
id: P41
title: Python — SQLAlchemy Read Replicas
audience:
  - developer
  - code-review
languages:
  - python
technologies: []
tier: highload
maturity: theory-only
evidence: []
implements:
  - A57
related:
  - C06
---
# Python — SQLAlchemy Read Replicas

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A57 · Read Replicas](../architecture/A57-read-replicas.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [P05 · Asynchronous SQLAlchemy Mapping](P05-sqlalchemy-orm.md)
- [P06 · Unit of Work with SQLAlchemy](P06-unit-of-work-sqlalchemy.md)

A SQLAlchemy service routes read traffic.

This design has no verified implementation in the reference set.
Test it before adoption.

## Implementation Rules

1. Build distinct SQLAlchemy engines and session factories for the
   writer and follower.
2. Choose a route before opening a session.
3. Treat unknown lag as unsafe for bounded reads.
4. Send mutations and strict reads to the primary and protect
   fallback with a quota.

## Good Example

Treat negative or missing lag as unavailable evidence. Acquire a
fallback permit before redirecting a stale-tolerant read to the writer.

A caller that just changed a resource needs a fresh view.
Route it to the writer unless the follower proves it has reached
the required revision.
Never move a live ORM transaction to another engine.

[View Python example for P41](references/P41.py.txt)

### Lagging replica

#### Arrange

Write a record on the primary and retain the commit position.
Pause replay before that position on a test replica.

#### Exercise the boundary

Route a strict lookup and an ordinary list request.
Mark the lag sample unknown and repeat both requests.

#### Inspect the outcome

Record selected destinations and returned versions.
Unknown lag cannot satisfy a freshness guarantee that requires
proof of replay.

### A57 · Read Replicas

Send write prerequisites and read-your-write requests to the
writer.
Protect primary fallback with a separate concurrency quota and
reject excess requests instead of moving all follower traffic to
the primary.

Stop replication for one shard.
Check another shard remains eligible and measure primary
concurrency during the outage and recovery.

### Review against A57

Classify each query by consistency requirement.
Measure replica freshness per shard.
Treat missing, stale or failed lag observations as ineligible for
a bounded-staleness query.

Followers increase read capacity but add lag and failover
decisions.

### Regression check

Simulate missing lag metrics and an immediate read after commit.
Check both select the primary and enforce its fallback concurrency
cap.

## Anti-Pattern

Switching engines midway through a transaction or routing by SQL
text alone.

## Verification

Delay and disconnect the replica.
Assert known stale and unknown lag produce the intended route.
Exhaust fallback capacity and verify a controlled failure instead
of unlimited writer pressure.
