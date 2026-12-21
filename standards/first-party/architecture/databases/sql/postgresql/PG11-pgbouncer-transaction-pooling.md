---
id: PG11
title: PgBouncer Transaction Pooling
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [postgresql, pgbouncer]
tier: production
maturity: theory-only
evidence: []
related: [PG07, PG12]
---
# PgBouncer Transaction Pooling

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Share PostgreSQL backends across short API
transactions while preserving tenant
isolation.

### Related mechanisms

- [PG07 · PostgreSQL SELECT FOR UPDATE](PG07-postgresql-select-for-update.md)
- [PG12 · PostgreSQL WAL Retention and Replication Slots](PG12-wal-retention-and-replication-slots.md)

## Normative Rules

- Set pool_mode = transaction for compatible
  clients.
- Keep every operation that needs one backend
  inside a transaction.
- Reserve independent connections for
  session-bound workers.

## Boundary Constraints

The next transaction may use a different
server connection.

Session SET values and LISTEN subscriptions
cannot follow a client across that boundary.

## Example

```sql
BEGIN;
SET LOCAL statement_timeout = '250ms';
SELECT pg_backend_pid(), current_setting('statement_timeout');
COMMIT;
```

Use two clients and one server slot.

Run a second transaction from the other client
after the first commit.

Compare the effective timeout with the server
default.

### Decision table

| Observation | Action |
| --- | --- |
| One transaction owns all state | Use the shared pool |
| Worker depends on LISTEN | Use a session connection |

### Operational response

Inspect SHOW POOLS for waiting clients and
active servers.

Roll back abandoned work before increasing the
server budget.

## Trade-offs

Multiplexing saves backend memory.

Long idle transactions pin capacity even when
the client sends no queries.

## Verification Signals

Hold one transaction open and confirm the
other waits.

Release the slot and check that local settings
disappeared.

### Technical reference

[PgBouncer Transaction Pooling — www.pgbouncer.org](https://www.pgbouncer.org/features.html)

## Anti-Patterns

Assuming a stable backend PID across requests.
