---
id: S50
title: C# — Event Sourcing .NET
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
    path: standards/first-party/csharp/references/S50.cs.txt
    kind: code
implements:
  - A62
related:
  - C06
---
# C# — Event Sourcing .NET

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A62 · Event Sourcing and Projections](../architecture/A62-event-sourcing-and-projections.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [S05 · EF Core Persistence](S05-efcore-persistence.md)
- [S06 · Unit of Work with EF Core](S06-unit-of-work-efcore.md)

A .NET aggregate rebuilds from an event stream.

## Implementation Rules

1. Load an aggregate from its snapshot and the ordered tail.
2. Append pending events with the expected stream version.
3. Publish integration facts through the same durable commit where
   supported.

## Good Example

Two handlers read version twelve.
Only one can append at the next position.
The loser reloads the stream and reevaluates the business rule before
attempting another append.

[View C# example for S50](references/S50.cs.txt)

### Snapshot at the wrong revision

#### Arrange

Build a stream with a known result and save a snapshot at an
intermediate revision.
Keep the remaining events ordered.

#### Exercise the boundary

Replay the complete stream and compare it with a restored snapshot plus
the exclusive tail.
Repeat with an incompatible snapshot format.

#### Inspect the outcome

Discard an unusable snapshot and rebuild from history.
Compare final state, revision and pending event count across both valid
paths.

### A62 · Event Sourcing and Projections

Append the batch and its delivery intent atomically.
During replay apply historical state transitions without generating new
pending events.
A projection advances its watermark with its update and rejects older
versions.

Race two appends at one revision.
Compare full replay with snapshot plus tail.
Rebuild while publishing and check no notification or debit repeats.

### Review against A62

Use current-state persistence unless history or deterministic
reconstruction justifies an event stream.
Define event schema evolution, expected revision and snapshot validity
before adopting replay.

History enables temporal queries but requires event evolution and replay
tooling.

### Regression check

Race two appends with identical expected revision.
Require one conflict and compare a replayed projection with the live
watermark.

## Anti-Pattern

Assuming SQL Server read committed snapshot isolation alone prevents
concurrent appends at one revision.

## Verification

Compare complete replay with snapshot restoration.
Check that replay emits no new outbound messages and that concurrent
appends cannot overwrite history.
