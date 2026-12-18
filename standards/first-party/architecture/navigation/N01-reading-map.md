---
id: N01
title: System Design Reading Map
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
related: [A01]
---
# System Design Reading Map

## Scope

Choose the smallest set of contracts needed for a design decision.
Start with the owner of the fact and the operation that changes it.

## Normative Rules

For a write, identify its atomic boundary before selecting a delivery mechanism.
For a read, establish freshness before adding replicas or a cache.
Follow a related link only when the current document leaves a decision open.

## Boundary Constraints

The base package is self-contained.
When a language package is installed, follow its map relative to the standards root.
For Python use `python/navigation/N03-reading-map.md`.
For C# use `csharp/navigation/N04-reading-map.md`.
Follow only links needed to resolve an open question. Skip IDs already read.
Apply local decisions and the active technology profile before taking implementation details
from a linked guide.

## Example

A bounded write with asynchronous publication needs A09 and A10.
Add A12 when the receiver coordinates a workflow.
Use N02 to select the concrete broker implementation.

### Service boundaries

- [A01 · Bounded Contexts](../A01-bounded-contexts.md) · [A02 · Repository Layout](../A02-repository-layout.md) · [A03 · Layers and Dependency Rule](../A03-layers-and-dependency-rule.md)
- [A20 · Hexagonal Ports and Adapters](../A20-hexagonal-ports-and-adapters.md) · [A37 · Modular Monolith](../A37-modular-monolith.md) · [A38 · Feature Organization](../A38-feature-organization.md)
- [C01 · Folder Structure Checklist](../../common/C01-folder-structure-checklist.md) · [C02 · Naming and Modules](../../common/C02-naming-and-modules.md) · [C05 · Vertical Slice Recipe](../../common/C05-vertical-slice-recipe.md)

### Domain and application contracts

- [A04 · Domain Model](../A04-domain-model.md) · [A05 · Local CQRS](../A05-cqrs-local.md) · [A06 · Result and Errors](../A06-result-and-errors.md)
- [A13 · Dependency Injection](../A13-dependency-injection.md) · [A28 · Boundary Validation and DTOs](../A28-boundary-validation-and-dto.md) · [C03 · Error Code Registry](../../common/C03-error-code-registry.md)

### HTTP and integration

- [A07 · HTTP Contract](../A07-http-contract.md) · [A14 · Service Security](../A14-service-security.md) · [A15 · Real-Time Updates](../A15-realtime-updates.md)
- [A29 · External Integrations](../A29-external-integrations.md) · [A30 · Structured Logging and Correlation](../A30-structured-logging-and-correlation.md) · [A40 · Synchronous Service Calls](../A40-synchronous-service-calls.md)
- [A41 · API Versioning](../A41-api-versioning.md) · [A51 · HTTP Edge and Gateway](../A51-http-edge-and-gateway.md) · [A61 · BFF and Client Edge](../A61-bff-and-client-edge.md)
- [A64 · OIDC Token Exchange and Zero Trust](../A64-oidc-token-exchange-and-zero-trust.md) · [A71 · Webhooks and Event Ingestion](../A71-webhooks-and-event-ingestion.md) · [C04 · API Contract Examples](../../common/C04-api-contract-examples.md)
- [C13 · NGINX Gateway Configuration](../../common/C13-gateway-nginx-config.md)

### Persistence and consistency

- [A08 · Persistence with an ORM](../A08-persistence-orm.md) · [A09 · Unit of Work](../A09-unit-of-work.md) · [A11 · Concurrency Control](../A11-concurrency-control.md)
- [A21 · PostgreSQL as a System of Record](../A21-data-store-postgresql.md) · [A25 · Object Storage](../A25-object-storage.md) · [A27 · Schema Migrations](../A27-schema-migrations.md)
- [A42 · Repository and Specification](../A42-repository-and-specification.md) · [A46 · Read Models and Query Scaling](../A46-read-models-and-query-scaling.md) · [A47 · Consistency Model](../A47-consistency-model.md)
- [A57 · Read Replicas](../A57-read-replicas.md) · [A58 · Sharding and Partitioning](../A58-sharding-and-partitioning.md) · [A62 · Event Sourcing and Projections](../A62-event-sourcing-and-projections.md)
- [A65 · Polyglot Persistence and NoSQL Search](../A65-polyglot-persistence-and-nosql-search.md) · [A66 · Keyset Pagination and Batching](../A66-keyset-pagination-and-batching.md) · [A67 · Database Maintenance and Retention](../A67-database-maintenance-and-retention.md)
- [A68 · Distributed Systems Invariants](../A68-distributed-systems-invariants.md)

### Delivery and orchestration

- [A10 · Outbox, Inbox and Idempotency](../A10-outbox-inbox-idempotency.md) · [A12 · Messaging and Workflow](../A12-messaging-and-workflow.md) · [A22 · Redis Caches and Streams](../A22-cache-and-streams-redis.md)
- [A23 · Reliable Delivery with RabbitMQ](../A23-message-broker-rabbitmq.md) · [A53 · Messaging Transport Selection](../A53-messaging-transport-selection.md) · [A59 · Event Streaming with Kafka](../A59-event-streaming-kafka.md)
- [A63 · Distributed Saga and Compensation](../A63-distributed-saga-and-compensation.md)

### Capacity and resilience

- [A18 · Proportionate Reliability](../A18-proportionate-reliability.md) · [A39 · Caching Strategy](../A39-caching-strategy.md) · [A43 · Scaling Strategy and Proportionality](../A43-scaling-strategy-and-proportionality.md)
- [A44 · Stateless Services](../A44-stateless-services.md) · [A45 · Resilience Patterns](../A45-resilience-patterns.md) · [A49 · Availability and Recovery](../A49-availability-and-recovery.md)
- [A50 · Cache Invalidation](../A50-cache-invalidation.md) · [A54 · Circuit Breaker](../A54-circuit-breaker.md) · [A55 · Bulkhead Isolation](../A55-bulkhead-isolation.md)
- [A56 · Cache Stampede Protection](../A56-cache-stampede-protection.md) · [A72 · Capacity Estimation and Sizing](../A72-capacity-estimation-and-sizing.md) · [A73 · Runtime Profiling and Diagnostics](../A73-runtime-profiling-and-diagnostics.md)
- [C11 · Performance Checklist](../../common/C11-performance-checklist.md) · [C12 · Common Design Mistakes](../../common/C12-common-design-mistakes.md)

### Telemetry and objectives

- [A16 · Observability](../A16-observability.md) · [A31 · Distributed Tracing](../A31-distributed-tracing.md) · [A32 · Async Trace Propagation](../A32-async-trace-propagation.md)
- [A33 · Metrics and Cardinality](../A33-metrics-and-cardinality.md) · [A34 · Health and Readiness](../A34-health-and-readiness.md) · [A35 · Alerting and Dashboards](../A35-alerting-and-dashboards.md)
- [A36 · Local Observability Stack](../A36-local-observability-stack.md) · [A48 · Service-Level Objectives](../A48-service-level-objectives.md) · [A52 · Load and Capacity Testing](../A52-load-and-capacity-testing.md)
- [C09 · Observability Checklist](../../common/C09-observability-checklist.md) · [C10 · Observability Smoke Recipe](../../common/C10-observability-smoke-recipe.md) · [C17 · k6 Load Test Recipe](../../common/C17-k6-load-test-recipe.md)

### Deployment and migration

- [A24 · Configuration and Secrets](../A24-configuration-and-secrets.md) · [A26 · Containerization and Runtime](../A26-containerization-and-runtime.md) · [A60 · Container Orchestration with Kubernetes](../A60-container-orchestration-kubernetes.md)
- [A69 · GitOps Deployment and CI/CD](../A69-gitops-deployment-and-ci-cd.md) · [A70 · Legacy Migration with a Strangler Facade and Shadow Reads](../A70-legacy-migration-strangler-and-shadow-run.md) · [C14 · Production Rollout Checklist](../../common/C14-production-rollout-checklist.md)
- [C15 · Container Hardening and Graceful Shutdown](../../common/C15-container-hardening-and-graceful-shutdown.md)

### Review and operations

- [A17 · Testing Strategy](../A17-testing-strategy.md) · [A19 · Decision Records](../A19-decision-records.md) · [C06 · Standards Review Checklist](../../common/C06-standards-review-checklist.md)
- [C07 · Definition of Done](../../common/C07-definition-of-done.md) · [C08 · Technology Roles Matrix](../../common/C08-technology-roles-matrix.md) · [C16 · Architecture Guardrails Checklist](../../common/C16-architecture-guardrails-checklist.md)
- [C18 · Postmortem and RFC Template](../../common/C18-postmortem-and-rfc-template.md) · [N02 · Technology and Operations Reading Map](N02-reading-map.md) · [N05 · Database and Infrastructure Operations](N05-reading-map.md)

## Trade-offs

Opening the entire catalog consumes context and can introduce conflicting provider assumptions.
A narrow route can miss downstream guarantees unless the reader follows the delivery boundary.

## Verification Signals

Record the IDs that justify the decision.
Verify that every externally visible effect has an owner and a recovery rule.

## Anti-Patterns

Inferring a requirement from a neighboring technology whose adapter is absent.
