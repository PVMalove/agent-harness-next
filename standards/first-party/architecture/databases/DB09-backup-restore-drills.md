---
id: DB09
title: Backup Restore Drills
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: []
tier: production
maturity: theory-only
evidence: []
related: [PG13, SD04]
---
# Backup Restore Drills

## Scope

[N05 · Database and Infrastructure Operations](../navigation/N05-reading-map.md)

Measure whether a backup can restore
usable service within the agreed outage
and data loss limits.

### Related mechanisms

- [PG13 · PostgreSQL Point-in-Time Recovery](sql/postgresql/PG13-point-in-time-recovery.md)
- [SD04 · Regional Disaster Recovery and Write Fencing](../system-design/SD04-regional-disaster-recovery-and-write-fencing.md)

## Normative Rules

- Choose an independent recovery
  environment.
- Include keys, roles and application
  migrations in the exercise.
- Start the clock when the incident is
  declared.

## Boundary Constraints

A completed backup job does not
establish readability.

Disable payment dispatch, webhooks and
scheduled jobs on the restored copy.

## Example

```text
12:00 incident declared
11:53 last recovered commit
12:26 service checks complete
```

With a five-minute data loss target and
a thirty-minute recovery target, the
seven-minute gap fails even though the
service returns in twenty-six minutes.

### Decision table

| Observation | Action |
| --- | --- |
| Service ready but marker too old | Fail the data loss objective |
| Correct state returned too late | Fail the recovery time objective |

### Operational response

Locate the last verified transaction
using an independent journal.

Separate time spent obtaining access
from transfer, replay and application
startup.

## Trade-offs

Full recovery exercises cost more than
checksum checks.

They also expose missing privileges and
incompatible binaries.

## Verification Signals

Restore without production credentials.

Compare row counts, sampled business
totals and the last committed marker.

Record cleanup evidence.

### Technical reference

[Backup Restore Drills — docs.aws.amazon.com](https://docs.aws.amazon.com/aws-backup/latest/devguide/restore-testing.html)

## Anti-Patterns

Stopping the timer when a volume
attaches.
