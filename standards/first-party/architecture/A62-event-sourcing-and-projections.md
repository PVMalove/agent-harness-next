---
id: A62
title: Event Sourcing and Projections
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: highload
maturity: reference
evidence:
  - repo: agent-harness-next
    path: issues/834
    kind: spec
related:
  - A46
---
# Event Sourcing and Projections

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A46 · Read Models and Query Scaling](A46-read-models-and-query-scaling.md)

The sequence of business transitions must be reproducible.

## Normative Rules

1. Use current-state persistence unless history or deterministic
   reconstruction justifies an event stream.
2. Define event schema evolution, expected revision and snapshot
   validity before adopting replay.

## Boundary Constraints

Append the batch and its delivery intent atomically.
During replay apply historical state transitions without
generating new pending events.
A projection advances its watermark with its update and rejects
older versions.

## Example

```sql
CREATE UNIQUE INDEX one_event_per_revision
ON events (stream_id, revision);
```

### Snapshot at the wrong revision

#### Arrange

Build a stream with a known result and save a snapshot at an
intermediate revision.
Keep the remaining events ordered.

#### Exercise the boundary

Replay the complete stream and compare it with a restored snapshot
plus the exclusive tail.
Repeat with an incompatible snapshot format.

#### Inspect the outcome

Discard an unusable snapshot and rebuild from history.
Compare final state, revision and pending event count across both
valid paths.

### S50 · C# — Event Sourcing .NET

Load an aggregate from its snapshot and the ordered tail.
Append pending events with the expected stream version.
Publish integration facts through the same durable commit where
supported.

### A46 · Read Models and Query Scaling

Consume durable changes by source version.
Record the applied revision and expose lag.
Rebuild against a known source position, catch up live changes and
compare at a common watermark before switching.

Inject duplicate, stale and out-of-order events.
A stale projection cannot overwrite a newer record.
Explain whether a revision gap requires replay or a fresh
snapshot.

## Trade-offs

History enables temporal queries but requires event evolution and
replay tooling.

## Verification Signals

Race two appends at one revision.
Compare full replay with snapshot plus tail.
Rebuild while publishing and check no notification or debit
repeats.

[Catalog evidence, A62](https://github.com/PVMalove/agent-harness-next/issues/834)
Replay the aggregate history and verify the version after each applied event.

## Anti-Patterns

Recomputing a past price from today’s rate during replay.
