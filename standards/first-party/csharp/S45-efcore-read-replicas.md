---
id: S45
title: C# — EF Core Read Replicas
audience:
  - developer
  - code-review
languages:
  - csharp
technologies: []
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S45.cs.txt
    kind: code
implements:
  - A57
related:
  - C06
---
# C# — EF Core Read Replicas

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A57 · Read Replicas](../architecture/A57-read-replicas.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [S05 · EF Core Persistence](S05-efcore-persistence.md)
- [S06 · Unit of Work with EF Core](S06-unit-of-work-efcore.md)

EF Core reads from a PostgreSQL replica.

## Implementation Rules

1. Use separate context factories for primary and replica
   reads.
2. Route strict reads to the primary.
3. Bound fallback traffic when replica lag exceeds the
   allowed window or cannot be measured.

## Good Example

The order confirmation immediately follows checkout and
needs the committed order.
A historical list may tolerate replication delay under its
declared freshness contract.

[View C# example for S45](references/S45.cs.txt)

### Lagging replica

#### Arrange

Write a record on the primary and retain the commit
position.
Pause replay before that position on a test replica.

#### Exercise the boundary

Route a strict lookup and an ordinary list request.
Mark the lag sample unknown and repeat both requests.

#### Inspect the outcome

Record selected destinations and returned versions.
Unknown lag cannot satisfy a freshness guarantee that
requires proof of replay.

### A57 · Read Replicas

Send write prerequisites and read-your-write requests to
the writer.
Protect primary fallback with a separate concurrency quota
and reject excess requests instead of moving all follower
traffic to the primary.

Stop replication for one shard.
Check another shard remains eligible and measure primary
concurrency during the outage and recovery.

### Review against A57

Classify each query by consistency requirement.
Measure replica freshness per shard.
Treat missing, stale or failed lag observations as
ineligible for a bounded-staleness query.

Followers increase read capacity but add lag and failover
decisions.

### Regression check

Inject missing or stale lag and exhaust fallback quota.
Check controlled rejection and primary routing for
immediate read-after-write.

## Anti-Pattern

Switching a tracking DbContext to a follower after a
write.

## Verification

Pause replication after a write.
Inspect the selected connection for both requests and
ensure the replica identity cannot execute updates.
