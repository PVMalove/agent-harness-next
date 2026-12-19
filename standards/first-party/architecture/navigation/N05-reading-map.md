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
  - repo: agent-harness-next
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

### PostgreSQL
- Index access — [PG01](../databases/sql/postgresql/PG01-postgresql-multicolumn-b-tree-indexes.md) · [PG02](../databases/sql/postgresql/PG02-postgresql-partial-index-predicates.md) · [PG03](../databases/sql/postgresql/PG03-postgresql-concurrent-index-creation.md)
- Maintenance — [PG04](../databases/sql/postgresql/PG04-postgresql-vacuum-and-dead-tuple-reuse.md) · [PG05](../databases/sql/postgresql/PG05-postgresql-autovacuum-thresholds.md) · [PG06](../databases/sql/postgresql/PG06-postgresql-analyze-and-column-statistics.md)
- Concurrency — [PG07](../databases/sql/postgresql/PG07-postgresql-select-for-update.md) · [PG08](../databases/sql/postgresql/PG08-postgresql-skip-locked-batch-claims.md) · [PG09](../databases/sql/postgresql/PG09-postgresql-serializable-transactions.md)
- Partitioning and pooling — [PG10](../databases/sql/postgresql/PG10-postgresql-range-partitioning-and-pruning.md) · [PG11](../databases/sql/postgresql/PG11-pgbouncer-transaction-pooling.md)
- WAL and recovery — [PG12](../databases/sql/postgresql/PG12-wal-retention-and-replication-slots.md) · [PG13](../databases/sql/postgresql/PG13-point-in-time-recovery.md)
- Recovery and schema changes — [DB09](../databases/DB09-backup-restore-drills.md) · [DB10](../databases/DB10-expand-contract-migrations.md)

### MySQL and SQL Server
- InnoDB indexes and locks — [MY01](../databases/sql/mysql/MY01-mysql-composite-secondary-indexes.md) · [MY02](../databases/sql/mysql/MY02-innodb-locking-reads-with-for-update.md) · [MY04](../databases/sql/mysql/MY04-innodb-gap-and-next-key-locks.md)
- Purge and buffer pool — [MY03](../databases/sql/mysql/MY03-innodb-purge-lag-and-undo-history.md) · [MY06](../databases/sql/mysql/MY06-buffer-pool-pressure.md)
- Online changes and GTID — [MY05](../databases/sql/mysql/MY05-online-ddl-and-metadata-locks.md) · [MY07](../databases/sql/mysql/MY07-gtid-replica-catch-up.md)
- SQL Server indexes — [MS01](../databases/sql/sql-server/MS01-sql-server-nonclustered-indexes-with-include.md) · [MS02](../databases/sql/sql-server/MS02-sql-server-filtered-indexes.md) · [MS03](../databases/sql/sql-server/MS03-sql-server-index-maintenance-decisions.md)
- Queue claims and isolation — [MS04](../databases/sql/sql-server/MS04-sql-server-updlock-and-readpast-queue-claims.md) · [MS05](../databases/sql/sql-server/MS05-read-committed-snapshot-isolation.md)
- Plan variants — [MS06](../databases/sql/sql-server/MS06-parameter-sensitive-plans.md)

### SQLite and document databases
- SQLite reads and writes — [SL01](../databases/sql/sqlite/SL01-sqlite-covering-indexes-and-query-plans.md) · [SL02](../databases/sql/sqlite/SL02-sqlite-begin-immediate-and-busy-handling.md)
- File maintenance — [SL03](../databases/sql/sqlite/SL03-sqlite-vacuum-and-file-compaction.md) · [SL04](../databases/sql/sqlite/SL04-wal-checkpoint-starvation.md)
- MongoDB indexes — [MG01](../databases/nosql/mongodb/MG01-mongodb-compound-index-key-order.md) · [MG02](../databases/nosql/mongodb/MG02-mongodb-ttl-index-expiration.md)
- Durability and routing — [MG03](../databases/nosql/mongodb/MG03-write-concern-and-majority-commit.md) · [MG04](../databases/nosql/mongodb/MG04-change-stream-resume-tokens.md) · [MG05](../databases/nosql/mongodb/MG05-shard-key-selection.md)
- Cassandra consistency and deletion — [CS01](../databases/nosql/cassandra/CS01-consistency-levels.md) · [CS02](../databases/nosql/cassandra/CS02-tombstones-and-compaction.md)

### Search and analytical storage
- Vector indexes — [VX01](../databases/vector/pgvector/VX01-pgvector-hnsw-graph-indexes.md) · [VX02](../databases/vector/pgvector/VX02-pgvector-ivfflat-lists-and-probes.md)
- OpenSearch generations and shards — [OS01](../databases/search/opensearch/OS01-alias-based-reindexing.md) · [OS02](../databases/search/opensearch/OS02-shard-sizing.md)
- ClickHouse parts — [CH01](../databases/columnar/clickhouse/CH01-merge-pressure-and-part-count.md)
- S3 uploads — [OBJ01](../technologies/s3/OBJ01-multipart-upload-recovery.md)

### Delivery and stream processing
- RabbitMQ publishing — [MQ01](../brokers/rabbitmq/MQ01-rabbitmq-publisher-confirms.md) · [MQ04](../brokers/rabbitmq/MQ04-mandatory-publishing-and-returns.md)
- Prefetch and dead letters — [MQ02](../brokers/rabbitmq/MQ02-rabbitmq-consumer-prefetch.md) · [MQ03](../brokers/rabbitmq/MQ03-rabbitmq-dead-letter-routing.md)
- Kafka production — [KF01](../brokers/kafka/KF01-kafka-idempotent-producer-configuration.md) · [KF05](../brokers/kafka/KF05-min-insync-replicas-and-acks.md)
- Offsets and ownership — [KF02](../brokers/kafka/KF02-kafka-consumer-poll-and-offset-control.md) · [KF03](../brokers/kafka/KF03-consumer-rebalance-and-partition-revocation.md)
- Transactions and compaction — [KF04](../brokers/kafka/KF04-transactions-and-read-committed.md) · [KF06](../brokers/kafka/KF06-log-compaction-and-tombstones.md)
- JetStream duplicates — [JS01](../brokers/nats/JS01-publish-deduplication.md)
- Flink recovery — [FL01](../technologies/flink/FL01-checkpoint-recovery.md)

### Redis
- Expiration and iteration — [RC01](../cache/redis/RC01-redis-expiration-and-conditional-ttl-updates.md) · [RC02](../cache/redis/RC02-redis-scan-cursor-iteration.md)
- Stream recovery — [RC03](../cache/redis/RC03-redis-streams-xautoclaim-recovery.md)
- Routing and failover — [RC04](../cache/redis/RC04-cluster-slots-and-redirections.md) · [RC05](../cache/redis/RC05-sentinel-failover-and-client-recovery.md)
- Durability — [RC06](../cache/redis/RC06-aof-rewrite-and-durability.md)

### Deployment and identity
- Kubernetes health and scaling — [KO01](../devops/kubernetes/KO01-kubernetes-probe-configuration.md) · [KO02](../devops/kubernetes/KO02-kubernetes-horizontal-pod-autoscaler-limits.md)
- Disruptions and resources — [KO03](../devops/kubernetes/KO03-pod-disruption-budgets.md) · [KO04](../devops/kubernetes/KO04-resource-requests-and-cpu-throttling.md) · [KO05](../devops/kubernetes/KO05-graceful-pod-termination.md)
- Helm and Argo CD — [HM01](../devops/helm/HM01-values-precedence-and-rendering.md) · [AR01](../devops/argocd/AR01-sync-waves-and-health-gates.md)
- Certificate and credential rotation — [DO05](../devops/DO05-tls-certificate-rotation.md) · [DO06](../devops/DO06-secret-rotation-and-overlapping-credentials.md)
- Keycloak signing keys — [KC01](../technologies/keycloak/KC01-signing-key-rotation.md)

### Network and telemetry
- gRPC deadlines and WebSocket resume — [GR01](../technologies/grpc/GR01-deadline-propagation-and-cancellation.md) · [WS01](../technologies/websocket/WS01-reconnect-and-resume.md)
- Envoy ejection — [EV01](../technologies/envoy/EV01-outlier-detection.md)
- Prometheus rules — [MT01](../observability/prometheus/MT01-prometheus-recording-rules.md) · [MT02](../observability/prometheus/MT02-prometheus-alert-state-and-label-identity.md)
- Metrics and export — [MT03](../observability/prometheus/MT03-label-cardinality-control.md) · [MT04](../observability/prometheus/MT04-histogram-buckets-and-quantiles.md) · [MT05](../observability/prometheus/MT05-remote-write-backpressure.md)
- Tracing and export storage — [OT01](../observability/opentelemetry/OT01-context-propagation-across-queues.md) · [OT02](../observability/opentelemetry/OT02-persistent-export-queues.md)
- Loki labels — [LG01](../observability/loki/LG01-stream-label-cardinality.md)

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
