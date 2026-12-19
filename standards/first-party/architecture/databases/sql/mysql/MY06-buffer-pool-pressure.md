---
id: MY06
title: InnoDB Buffer Pool Pressure
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [mysql]
tier: production
maturity: theory-only
evidence: []
related: [MY01, MY03]
---
# InnoDB Buffer Pool Pressure

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Distinguish cold pages from
persistent cache pressure on an
InnoDB read workload.

### Related mechanisms

- [MY01 · MySQL Composite Secondary Indexes](MY01-mysql-composite-secondary-indexes.md)
- [MY03 · InnoDB Purge Lag and Undo History](MY03-innodb-purge-lag-and-undo-history.md)

## Normative Rules

- Sample physical reads and
  logical requests over the same
  interval.
- Record query mix and resident
  memory.
- Reserve headroom for connections
  and other allocations.

## Boundary Constraints

Global counters span many queries
and may reset at restart.

A high hit ratio can hide a costly
minority of random reads.

## Example

```sql
SHOW GLOBAL STATUS LIKE 'Innodb_buffer_pool_read%';
SHOW GLOBAL STATUS LIKE 'Innodb_buffer_pool_wait_free';
```

For two million new requests and
twenty thousand new physical reads
the interval miss share is one
percent.

Compare the absolute disk rate
with the device budget.

### Decision table

| Observation | Action |
| --- | --- |
| Reads fall after warm-up | Record the cold start cost |
| Reads stay high on repeated scans | Check access paths and working set |

### Operational response

Correlate waits for clean pages
with dirty pages and flush
throughput.

Locate scans displacing hot rows
before increasing memory.

## Trade-offs

A larger pool can reduce reads but
leave insufficient memory for
sorting and concurrent sessions.

## Verification Signals

Repeat the same hot lookup set
before and after a scan.

Measure recovery time, disk reads
and tail latency separately.

### Technical reference

[InnoDB Buffer Pool Pressure — dev.mysql.com](https://dev.mysql.com/doc/refman/8.4/en/innodb-buffer-pool.html)

## Anti-Patterns

Using lifetime hit ratio as the
only capacity signal.
