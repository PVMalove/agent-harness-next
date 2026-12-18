---
id: N05
title: Database and Infrastructure Operations
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/1548
    kind: spec
related: [N01, N02]
---
# Database and Infrastructure Operations

## Scope

Use this map to select a single storage or runtime mechanism.
Start from the deployed engine and the statement or setting under review.

## Normative Rules

- Confirm the engine version, driver and effective configuration.
- Read the mechanism and its verification procedure before changing a default.
- Follow the linked dependency only when the operation crosses that boundary.
- Keep illustrative limits separate from measured production values.

## Boundary Constraints

A shared SQL spelling does not imply the same lock scope or isolation behavior.
Check the access plan with the actual parameter types and connection settings.
Run mutating examples only on an isolated fixture with representative data.

## Example

For a slow claim query, identify the selected rows and the lock owner first.
Use PG07 for a required row or PG08 for independent work on PostgreSQL.
For SQL Server use MS04 and check the database isolation settings.
Inspect the matching index before raising timeouts or adding workers.

### PostgreSQL access paths
- [PG01 · PostgreSQL Multicolumn B-Tree Indexes](../databases/sql/postgresql/PG01-postgresql-multicolumn-b-tree-indexes.md)
- [PG02 · PostgreSQL Partial Index Predicates](../databases/sql/postgresql/PG02-postgresql-partial-index-predicates.md)
- [PG03 · PostgreSQL Concurrent Index Creation](../databases/sql/postgresql/PG03-postgresql-concurrent-index-creation.md)

### PostgreSQL maintenance
- [PG04 · PostgreSQL VACUUM and Dead Tuple Reuse](../databases/sql/postgresql/PG04-postgresql-vacuum-and-dead-tuple-reuse.md)
- [PG05 · PostgreSQL Autovacuum Thresholds](../databases/sql/postgresql/PG05-postgresql-autovacuum-thresholds.md)
- [PG06 · PostgreSQL ANALYZE and Column Statistics](../databases/sql/postgresql/PG06-postgresql-analyze-and-column-statistics.md)

### PostgreSQL concurrency and partitioning
- [PG07 · PostgreSQL SELECT FOR UPDATE](../databases/sql/postgresql/PG07-postgresql-select-for-update.md)
- [PG08 · PostgreSQL SKIP LOCKED Batch Claims](../databases/sql/postgresql/PG08-postgresql-skip-locked-batch-claims.md)
- [PG09 · PostgreSQL Serializable Transactions](../databases/sql/postgresql/PG09-postgresql-serializable-transactions.md)
- [PG10 · PostgreSQL Range Partitioning and Pruning](../databases/sql/postgresql/PG10-postgresql-range-partitioning-and-pruning.md)

### MySQL InnoDB
- [MY01 · MySQL Composite Secondary Indexes](../databases/sql/mysql/MY01-mysql-composite-secondary-indexes.md)
- [MY02 · InnoDB Locking Reads with FOR UPDATE](../databases/sql/mysql/MY02-innodb-locking-reads-with-for-update.md)
- [MY03 · InnoDB Purge Lag and Undo History](../databases/sql/mysql/MY03-innodb-purge-lag-and-undo-history.md)

### SQL Server
- [MS01 · SQL Server Nonclustered Indexes with INCLUDE](../databases/sql/sql-server/MS01-sql-server-nonclustered-indexes-with-include.md)
- [MS02 · SQL Server Filtered Indexes](../databases/sql/sql-server/MS02-sql-server-filtered-indexes.md)
- [MS03 · SQL Server Index Maintenance Decisions](../databases/sql/sql-server/MS03-sql-server-index-maintenance-decisions.md)
- [MS04 · SQL Server UPDLOCK and READPAST Queue Claims](../databases/sql/sql-server/MS04-sql-server-updlock-and-readpast-queue-claims.md)

### SQLite
- [SL01 · SQLite Covering Indexes and Query Plans](../databases/sql/sqlite/SL01-sqlite-covering-indexes-and-query-plans.md)
- [SL02 · SQLite BEGIN IMMEDIATE and Busy Handling](../databases/sql/sqlite/SL02-sqlite-begin-immediate-and-busy-handling.md)
- [SL03 · SQLite VACUUM and File Compaction](../databases/sql/sqlite/SL03-sqlite-vacuum-and-file-compaction.md)

### MongoDB and pgvector
- [MG01 · MongoDB Compound Index Key Order](../databases/nosql/mongodb/MG01-mongodb-compound-index-key-order.md)
- [MG02 · MongoDB TTL Index Expiration](../databases/nosql/mongodb/MG02-mongodb-ttl-index-expiration.md)
- [VX01 · pgvector HNSW Graph Indexes](../databases/vector/pgvector/VX01-pgvector-hnsw-graph-indexes.md)
- [VX02 · pgvector IVFFlat Lists and Probes](../databases/vector/pgvector/VX02-pgvector-ivfflat-lists-and-probes.md)

### RabbitMQ and Kafka
- [MQ01 · RabbitMQ Publisher Confirms](../brokers/rabbitmq/MQ01-rabbitmq-publisher-confirms.md)
- [MQ02 · RabbitMQ Consumer Prefetch](../brokers/rabbitmq/MQ02-rabbitmq-consumer-prefetch.md)
- [MQ03 · RabbitMQ Dead-Letter Routing](../brokers/rabbitmq/MQ03-rabbitmq-dead-letter-routing.md)
- [KF01 · Kafka Idempotent Producer Configuration](../brokers/kafka/KF01-kafka-idempotent-producer-configuration.md)
- [KF02 · Kafka Consumer Poll and Offset Control](../brokers/kafka/KF02-kafka-consumer-poll-and-offset-control.md)

### Redis
- [RC01 · Redis Expiration and Conditional TTL Updates](../cache/redis/RC01-redis-expiration-and-conditional-ttl-updates.md)
- [RC02 · Redis SCAN Cursor Iteration](../cache/redis/RC02-redis-scan-cursor-iteration.md)
- [RC03 · Redis Streams XAUTOCLAIM Recovery](../cache/redis/RC03-redis-streams-xautoclaim-recovery.md)

### Kubernetes and Prometheus
- [KO01 · Kubernetes Probe Configuration](../devops/kubernetes/KO01-kubernetes-probe-configuration.md)
- [KO02 · Kubernetes Horizontal Pod Autoscaler Limits](../devops/kubernetes/KO02-kubernetes-horizontal-pod-autoscaler-limits.md)
- [MT01 · Prometheus Recording Rules](../observability/prometheus/MT01-prometheus-recording-rules.md)
- [MT02 · Prometheus Alert State and Label Identity](../observability/prometheus/MT02-prometheus-alert-state-and-label-identity.md)

### Design and technology selection
- [N01 · System Design Reading Map](N01-reading-map.md)
- [N02 · Technology and Operations Reading Map](N02-reading-map.md)

## Trade-offs

A narrow change is easier to verify but can shift pressure to another layer.
Check the next constrained resource before expanding concurrency.

## Verification Signals

Compare throughput and tail latency with the same workload before and after the change.
Confirm the invariant through an independent read after cancellation or restart.

## Anti-Patterns

Copying lock hints between engines or applying a maintenance rule without checking its scope.
