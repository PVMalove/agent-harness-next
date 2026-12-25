---
id: C08
title: Technology Roles Matrix
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: []
tier: core
maturity: example
evidence:
  - repo: agent-harness-next
    path: issues/834
    kind: spec
implements:
  - A21
  - A53
  - A65
---
# Technology Roles Matrix

## Scope

[N01 · System Design Reading Map](../architecture/navigation/N01-reading-map.md)
[N02 · Technology and Operations Reading Map](../architecture/navigation/N02-reading-map.md)

- [A21 · PostgreSQL as a System of Record](../architecture/A21-data-store-postgresql.md)
- [A53 · Messaging Transport Selection](../architecture/A53-messaging-transport-selection.md)
- [A65 · Polyglot Persistence and NoSQL Search](../architecture/A65-polyglot-persistence-and-nosql-search.md)

Assign a technology to an explicit role before adding a client or
deployment dependency.

## Implementation Rules

1. Identify the write owner and allowed readers.
2. State durability, ordering, tenant scope, recovery source and
   behavior on outage.
3. Select a supported existing adapter before adding a second library
   for the same capability.

## Good Example

| Technology | Permitted role | Reject | Rule |
| --- | --- | --- | --- |
| PostgreSQL, SQL Server | Owned transactional state or event stream | Peer writes to the owner's tables | A09, A21, A62 |
| MongoDB | Versioned document projection | Overwriting a newer view on replay | A65 |
| OpenSearch | Search through a read alias | Treating a stale hit as authorization | A46, A65 |
| Redis | Expiring read view, bounded local stream, protected session | Silent memory fallback on lost identity | A22, A39 |
| RabbitMQ | Routed delivery with confirms and consumer ACK | ACK before business commit | A23 |
| Kafka | Replayable partition history | Committing across an unfinished offset | A59 |
| S3 or MinIO | Private object bytes | Public object keys as access control | A25 |
| gRPC | Bounded synchronous batch | Remote loop inside a write transaction | A40 |
| WebSocket | Authorized change notification | Assuming no reconnect gap | A15 |
| Keycloak | Identity provider and scoped delegation | Admin credentials in the API host | A64 |
| NGINX | Forwarding and differentiated quotas | Trusting arbitrary actor headers | A51 |
| Helm and Argo CD | Versioned rollout of one deployment group | Unpinned production images | A69 |
| Docker | Reproducible service image | Mutable release tag alone | A69 |
| Kubernetes | Workload scheduling and rollout | Unlimited surge replicas | A60 |
| LGTM | Correlated logs, traces and metrics | Public telemetry endpoints | A36 |
| k6 | Release load test | Accepting a run with unreported drops | A52, C17 |
| MySQL | Transactional state | Replaying only the last statement after a deadlock | DB01 |
| SQLite | Local transactional file | Assuming concurrent writers scale independently | DB04 |
| Cassandra | Partition-local reads | Unbounded partitions | T03 |
| ClickHouse | Analytical scans | One tiny part per event | CH01 |
| NATS JetStream | Durable pull delivery | Assuming permanent publish deduplication | BR03, JS01 |
| Flink | Stateful stream processing | Assuming a checkpoint protects every external effect | FL01 |
| DynamoDB | Keyed access | Hot keys without a capacity plan | DB06 |
| Qdrant | Filtered vector retrieval | Mixing incompatible embeddings | DB08 |
| pgvector | Similarity search in PostgreSQL | Ignoring recall after filtering | DB07 |
| Envoy | Upstream isolation | Unlimited retries during overload | T10 |
| OpenTelemetry | Context and telemetry transport | Trusting baggage for authorization | OT01 |
| Prometheus | Aggregated service metrics | Per-request labels | MT03 |
| Terraform | Managed infrastructure state | Concurrent uncoordinated writers | DO04 |
| HLS | Segmented media playback | Publishing references to missing segments | T11 |
| PgBouncer | Connection multiplexing | Session state across pooled transactions | PG11 |
| Loki | Log streams | Indexing request IDs | LG01 |
| Locust | User workload simulation | Inferring arrival rate from user count | A52 |
| TLS | Authenticated transport | Bypassing peer verification during rotation | DO05 |

### Choosing replay semantics

#### Arrange

Specify whether a new subscriber must reconstruct the last day of
changes or only process newly assigned jobs.

#### Exercise the boundary

Add the subscriber after existing consumers finish.
Attempt recovery from a recorded position without disturbing their
progress.

#### Inspect the outcome

Check retention, ordering scope and independent consumer positions.
If history is gone, identify the durable source required for rebuilding.

### Filtering the catalog

Use the built-in slugs from the installed standards schema.
For example, select `mysql` and `nats-jetstream` in `technologies`.
A single matching tag admits a document if language and tier also match.
Use `custom_technologies` for project-specific additions.

## Anti-Pattern

Treating cache eviction as a business delete or a broker acknowledgement
as a database commit.

## Verification

Trace a write to every derived store.
Block access to the source database from a peer service.
Verify a replay or snapshot can restore each claimed rebuildable view.
