---
id: A62
title: Event Sourcing and Projections
audience: [architect, code-review]
languages: [any]
technologies: []
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A46]
---
# Event Sourcing and Projections

## Scope

The sequence of business transitions must be reproducible.

## Normative Rules

1. Append immutable facts with an expected stream version.
2. Rebuild state by replay and checkpoint projections with their updates.

## Boundary Constraints

Replay must suppress external effects. Decide explicitly when a conventional state table is sufficient.

## Example

```sql
CREATE UNIQUE INDEX one_event_per_revision
ON events (stream_id, revision);
```

## Trade-offs

History enables temporal queries but requires event evolution and replay tooling.

## Verification Signals

Replay from zero and from a snapshot to the same revision. Compare state and pending side effects.

## Anti-Patterns

Recomputing a past price from today’s rate during replay.
