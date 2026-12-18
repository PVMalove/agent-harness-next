---
id: N02
title: Technology and Operations Reading Map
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
related: [A43]
---
# Technology and Operations Reading Map

## Scope

[N05 · Database and Infrastructure Operations](N05-reading-map.md)

Select a technology by its required guarantees and failure limits.
Use the links below to open only the implementation details that affect
the current decision.

## Normative Rules

Check the deployed engine and client version before using a configuration
fragment.
Establish the authoritative data owner, durable position and rollback
route.
Use the measured workload to replace illustrative limits.

## Boundary Constraints

Use N01 for language-independent contracts.
For installed language implementations use N03 or N04 from INDEX.md.
A linked high-load mechanism is optional until the project requires its
guarantees.
An external manual supplies product semantics, not evidence of deployment.

## Example

For a logical change stream read T06 before BR02.
Check the database acknowledgement and Kafka offset independently.
Add T07 only when event-time aggregation is part of the pipeline.

### Relational engines and write semantics

- [DB01 · MySQL InnoDB Deadlocks and Transaction Replay](../databases/sql/DB01-mysql-innodb-deadlocks-and-transaction-replay.md) · [DB02 · PostgreSQL Execution Plans under Skew](../databases/sql/DB02-postgresql-execution-plans-under-skew.md)
- [DB03 · SQL Server Query Store and Plan Regression](../databases/sql/DB03-sql-server-query-store-and-plan-regression.md) · [DB04 · SQLite WAL and Single-Writer Capacity](../databases/sql/DB04-sqlite-wal-and-single-writer-capacity.md)
- [T06 · PostgreSQL Logical Decoding and CDC Checkpoints](../technologies/T06-postgresql-logical-decoding-and-cdc-checkpoints.md)

### Partitioned and analytical storage

- [DB05 · MongoDB Causal Sessions and Read Visibility](../databases/nosql/DB05-mongodb-causal-sessions-and-read-visibility.md) · [DB06 · DynamoDB Hot Keys and Write Distribution](../databases/nosql/DB06-dynamodb-hot-keys-and-write-distribution.md)
- [T03 · Cassandra Partition Keys and Clustering Order](../technologies/T03-cassandra-partition-keys-and-clustering-order.md) · [T04 · ClickHouse MergeTree Layout and Insert Batching](../technologies/T04-clickhouse-mergetree-layout-and-insert-batching.md)
- [T09 · UUIDv7 Encoding and Distributed Identifier Generation](../technologies/T09-uuidv7-encoding-and-distributed-identifier-generation.md)

### Search, filters and vector retrieval

- [DB07 · pgvector Recall and Filtered Nearest Neighbors](../databases/vector/DB07-pgvector-recall-and-filtered-nearest-neighbors.md) · [DB08 · Qdrant Payload Indexes and Embedding Migration](../databases/vector/DB08-qdrant-payload-indexes-and-embedding-migration.md)
- [T05 · OpenSearch Point-in-Time Pagination](../technologies/T05-opensearch-point-in-time-pagination.md) · [T12 · Bloom Filter Sizing and Safe Negative Lookups](../technologies/T12-bloom-filter-sizing-and-safe-negative-lookups.md)

### Durable delivery and event time

- [BR01 · RabbitMQ Quorum Queues and Majority Loss](../brokers/BR01-rabbitmq-quorum-queues-and-majority-loss.md) · [BR02 · Kafka Replay and External Side Effects](../brokers/BR02-kafka-replay-and-external-side-effects.md)
- [BR03 · NATS JetStream Pull Consumers and Redelivery](../brokers/BR03-nats-jetstream-pull-consumers-and-redelivery.md) · [T07 · Flink Event Time and Watermark Progress](../technologies/T07-flink-event-time-and-watermark-progress.md)

### Distributed and edge caches

- [CA01 · Redis Eviction and Origin Capacity](../cache/CA01-redis-eviction-and-origin-capacity.md) · [CA02 · Client-Side Cache Invalidation and Reconnection](../cache/CA02-client-side-cache-invalidation-and-reconnection.md)
- [CA03 · HTTP Shared Caches and Private Representations](../cache/CA03-http-shared-caches-and-private-representations.md) · [T01 · Redis Sorted Sets for Bounded Ordered Indexes](../technologies/T01-redis-sorted-sets-for-bounded-ordered-indexes.md)
- [T02 · Redis Lua for Atomic Conditional Updates](../technologies/T02-redis-lua-for-atomic-conditional-updates.md) · [T11 · HLS Segment Publication and Playlist Consistency](../technologies/T11-hls-segment-publication-and-playlist-consistency.md)

### Admission, deadlines and retries

- [SD01 · Admission Control and Tenant Fairness](../system-design/SD01-admission-control-and-tenant-fairness.md) · [SD02 · Cascading Failure and Retry Amplification](../system-design/SD02-cascading-failure-and-retry-amplification.md)
- [T08 · gRPC Request Hedging and Attempt Budgets](../technologies/T08-grpc-request-hedging-and-attempt-budgets.md) · [T10 · Envoy Upstream Circuit Breaking and Pool Limits](../technologies/T10-envoy-upstream-circuit-breaking-and-pool-limits.md)

### Ownership, recovery and duplicate requests

- [SD03 · Cell-Based Architecture and Failure Isolation](../system-design/SD03-cell-based-architecture-and-failure-isolation.md) · [SD04 · Regional Disaster Recovery and Write Fencing](../system-design/SD04-regional-disaster-recovery-and-write-fencing.md)
- [SD05 · Idempotent Commands and Ambiguous Commit Results](../system-design/SD05-idempotent-commands-and-ambiguous-commit-results.md)

### Release and infrastructure controls

- [DO01 · Build Provenance and Artifact Promotion](../devops/DO01-build-provenance-and-artifact-promotion.md) · [DO02 · Canary Analysis and Release Decisions](../devops/DO02-canary-analysis-and-release-decisions.md)
- [DO03 · Kubernetes Rolling Capacity and Rollback](../devops/DO03-kubernetes-rolling-capacity-and-rollback.md) · [DO04 · Terraform State Ownership and Interrupted Applies](../devops/DO04-terraform-state-ownership-and-interrupted-applies.md)

### Telemetry collection and service indicators

- [OB01 · OpenTelemetry Collector Backpressure and Loss](../observability/OB01-opentelemetry-collector-backpressure-and-loss.md) · [OB02 · Trace Sampling and Distributed Collector Routing](../observability/OB02-trace-sampling-and-distributed-collector-routing.md)
- [OB03 · Multiwindow SLO Burn Rate Alerts](../observability/OB03-multiwindow-slo-burn-rate-alerts.md) · [OB04 · Latency Histograms and Fleet Percentiles](../observability/OB04-latency-histograms-and-fleet-percentiles.md)
- [N01 · System Design Reading Map](N01-reading-map.md)

## Trade-offs

A second storage engine can reduce read cost but adds replication, rebuild
and upgrade work.
Include ownership and incident response in that decision.

## Verification Signals

Reproduce a failure at the handoff between two selected mechanisms.
Inspect durable data on both sides before calling recovery complete.

## Anti-Patterns

Copying example pool sizes, timeouts or retention values into production
without a capacity calculation.
