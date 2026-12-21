---
id: PG13
title: PostgreSQL Point-in-Time Recovery
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [postgresql]
tier: production
maturity: theory-only
evidence: []
related: [DB09, PG12]
---
# PostgreSQL Point-in-Time Recovery

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Restore a PostgreSQL cluster to the last
known good business event before a
destructive change.

### Related mechanisms

- [DB09 · Backup Restore Drills](../../DB09-backup-restore-drills.md)
- [PG12 · PostgreSQL WAL Retention and Replication Slots](PG12-wal-retention-and-replication-slots.md)

## Normative Rules

- Retain a compatible base backup and
  uninterrupted WAL.
- Pick a target after backup completion.
- Fence the restored instance from writers
  and downstream delivery.

## Boundary Constraints

A timestamp must include the time zone.

Recovery must follow the intended
timeline.

Missing segments can prevent the target
from being reached.

## Example

```text
restore_command = 'cp /archive/%f %p'
recovery_target_name = 'before_import'
recovery_target_action = 'pause'
```

In a lab archive a named restore point
between two committed markers.

Restore the earlier backup to a fresh data
directory.

Supply recovery.signal and the settings
above before startup.

### Decision table

| Observation | Action |
| --- | --- |
| Restore point precedes backup completion | Choose an older backup |
| Recovery reaches the wrong timeline | Recheck history before promotion |

### Operational response

Inspect recovery logs and the replay
position.

If the target cannot be reached, preserve
the failed copy and locate the missing
history.

## Trade-offs

Frequent backups reduce replay time but
consume storage and I/O bandwidth.

## Verification Signals

Check the first marker is present and the
second absent while replay is paused.

Reconcile external effects before cutover.

### Technical reference

[PostgreSQL Point-in-Time Recovery — www.postgresql.org](https://www.postgresql.org/docs/current/continuous-archiving.html)

## Anti-Patterns

Promoting a partial restore because the
database accepts connections.
