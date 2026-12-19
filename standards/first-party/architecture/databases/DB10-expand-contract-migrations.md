---
id: DB10
title: Expand and Contract Migrations
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: []
tier: production
maturity: theory-only
evidence: []
related: [DO03, MY05]
---
# Expand and Contract Migrations

## Scope

[N05 · Database and Infrastructure Operations](../navigation/N05-reading-map.md)

Change a populated schema while old and new
service versions process the same records.

### Related mechanisms

- [DO03 · Kubernetes Rolling Capacity and Rollback](../devops/DO03-kubernetes-rolling-capacity-and-rollback.md)
- [MY05 · MySQL Online DDL and Metadata Locks](sql/mysql/MY05-online-ddl-and-metadata-locks.md)

## Normative Rules

- Add a compatible field first.
- Keep one authoritative representation
  during transition.
- Backfill in bounded batches and reconcile
  concurrent edits before switching reads.

## Boundary Constraints

An old process can still write only the old
field.

A completed backfill alone cannot prove
compatibility with a rollback.

## Example

```text
v1: read old, write old
v2: read old, write both atomically
v3: read new, write both until rollback expires
```

For a display name rename, retire v1 writers
before the final reconciliation.

Populate missing names and compare versions
under concurrent updates.

Delay removal until no old reader remains.

### Decision table

| Observation | Action |
| --- | --- |
| Legacy writer still active | Keep old reads authoritative |
| Both representations agree after retirement | Switch reads behind a reversible flag |

### Operational response

Pause batches if lock waits rise.

Restore old reads while both fields still
agree.

Investigate discrepancies by primary key.

## Trade-offs

Dual writes increase transaction cost but
preserve a rollback path.

A destructive schema change closes that
path.

## Verification Signals

Exercise mixed versions and a failed
rollout.

Verify a stale batch cannot overwrite a
newer name.

### Technical reference

[Expand and Contract Migrations — www.prisma.io](https://www.prisma.io/docs/guides/database/data-migration)

## Anti-Patterns

Dropping a column in the release that first
stops reading it.
