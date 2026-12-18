---
id: N04
title: C# Implementation Reading Map
audience:
  - architect
  - developer
  - code-review
languages: [csharp]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/1548
    kind: spec
implements: [A03]
---
# C# Implementation Reading Map

## Scope

[N05 · Database and Infrastructure Operations](../../architecture/navigation/N05-reading-map.md)

Trace a .NET operation from the executable host through its typed use case to the adapter.
Start from the actual project reference graph and assembly registrations.

## Implementation Rules

Locate Core, Infrastructure and Hosts in S01.
Read the typed contracts before choosing decorators.
Inspect handler registration and scope lifetime together.
Apply the dispatcher that the solution actually uses.

Use the architecture links in each article for shared constraints.
The optional pipeline in S31 applies to an existing MediatR dispatcher.
S49 describes typed handlers with Scrutor.
Installing both chains can duplicate validation or transactions.

## Good Example

For an endpoint read S08 and S20, then S04 and S03.
Follow S49 for decorator order and S06 for commit ownership.
Inspect S19 if the commit must schedule work.

### Solution and host composition

- [S01 · Solution Layout](../S01-solution-layout.md) · [S09 · Dependency Injection with Microsoft.Extensions](../S09-di-microsoft-extensions.md)
- [S12 · Configuration and Secrets](../S12-configuration-and-secrets.md) · [S16 · Hexagonal Ports](../S16-hexagonal-ports-csharp.md)
- [S30 · Modular Monolith](../S30-modular-monolith-csharp.md) · [S56 · Architecture Tests with Reflection](../S56-architecture-tests-reflection-dotnet.md)
- [S58 · .NET Concurrency and DI Safety](../S58-dotnet-concurrency-and-di-safety.md)

### Domain and dispatch

- [S02 · Domain Entities](../S02-domain-entities.md) · [S03 · Result Type](../S03-result-type.md)
- [S04 · Commands, Queries and Handlers](../S04-commands-queries-handlers.md) · [S20 · DTO Validation](../S20-dto-validation.md)
- [S31 · Optional MediatR Pipeline Behaviors](../S31-pipeline-behaviors-mediatr.md) · [S32 · Strongly Typed IDs](../S32-strongly-typed-ids.md)
- [S49 · Typed CQRS Handlers with Scrutor](../S49-cqrs-without-mediatr-scrutor.md)

### HTTP and identity

- [S08 · ASP.NET Adapters](../S08-aspnet-adapters.md) · [S24 · ASP.NET Core Request Context](../S24-request-context-middleware-aspnet.md)
- [S35 · ASP.NET Core API Versioning](../S35-api-versioning-aspnet.md) · [S41 · ASP.NET Core Rate Limiting](../S41-rate-limiting-aspnet.md)
- [S52 · ASP.NET Core Storefront BFF](../S52-bff-storefront-aspnet.md) · [S53 · OIDC, JWKS and Token Exchange](../S53-oidc-jwks-token-exchange-dotnet.md)

### Persistence and read models

- [S05 · EF Core Persistence](../S05-efcore-persistence.md) · [S06 · Unit of Work with EF Core](../S06-unit-of-work-efcore.md)
- [S07 · EF Core Migrations](../S07-migrations-efcore.md) · [S17 · PostgreSQL with Npgsql](../S17-postgresql-npgsql.md)
- [S36 · Specifications in EF Core](../S36-specification-pattern-efcore.md) · [S37 · Read Queries with Dapper](../S37-dapper-read-side.md)
- [S45 · EF Core Read Replicas](../S45-efcore-read-replicas.md) · [S46 · Shard Routing with EF Core](../S46-sharding-efcore.md)
- [S50 · Event Sourcing .NET](../S50-event-sourcing-dotnet.md) · [S54 · MongoDB and OpenSearch Read Models](../S54-mongodb-opensearch-readmodels-dotnet.md)
- [S57 · Outbox Retention and PostgreSQL Tuning](../S57-outbox-retention-and-pg-tuning-dotnet.md)

### Workers and messaging

- [S10 · RabbitMQ Messaging](../S10-messaging-rabbitmq.md) · [S11 · Background Services](../S11-background-services.md)
- [S18 · Redis Streams with StackExchange.Redis](../S18-redis-stackexchange.md) · [S19 · EF Core Outbox and Inbox](../S19-outbox-inbox-efcore.md)
- [S47 · Kafka Delivery with Confluent.Kafka](../S47-kafka-dotnet-client.md) · [S51 · MassTransit Sagas with EF Core](../S51-masstransit-saga-efcore.md)

### Client adapters and resilience

- [S22 · Telegram and External Clients](../S22-telegram-and-external-clients.md) · [S23 · S3 Object Storage](../S23-object-storage-s3-client.md)
- [S34 · gRPC Between Services](../S34-grpc-between-services.md) · [S38 · HTTP Resilience and Retry Budgets](../S38-resilience-http-resilience.md)
- [S42 · Circuit Breaker .NET](../S42-circuit-breaker-dotnet.md) · [S43 · Dependency Isolation](../S43-bulkhead-dotnet.md)

### Redis and freshness

- [S33 · Redis Caching Decorator](../S33-caching-decorator-redis.md) · [S39 · Cache TTL .NET](../S39-cache-ttl-dotnet.md)
- [S44 · Cache Stampede Protection](../S44-cache-stampede-dotnet.md)

### Observability and runtime

- [S13 · Structured Logging with Serilog](../S13-logging-serilog.md) · [S25 · OpenTelemetry .NET](../S25-opentelemetry-dotnet.md)
- [S26 · Metrics with System.Diagnostics](../S26-metrics-system-diagnostics.md) · [S27 · Outbox Trace Context .NET](../S27-outbox-trace-context-dotnet.md)
- [S28 · ASP.NET Core Health Checks](../S28-health-checks-aspnet.md) · [S29 · Observability Compose Overlay .NET](../S29-observability-compose-overlay-dotnet.md)
- [S55 · .NET Garbage Collection and Allocation Costs](../S55-dotnet-runtime-gc-and-zero-alloc.md)

### Tests and release

- [S14 · Service Tests with xUnit](../S14-testing-xunit.md) · [S15 · Quality Gate](../S15-quality-gate.md)
- [S21 · Service Roles in Docker Compose](../S21-docker-compose-dotnet-services.md) · [S40 · Load Testing](../S40-load-testing-csharp.md)
- [S48 · Kubernetes Deployment](../S48-kubernetes-dotnet-services.md) · [N01 · System Design Reading Map](../../architecture/navigation/N01-reading-map.md)
- [N02 · Technology and Operations Reading Map](../../architecture/navigation/N02-reading-map.md)

A minimal host isolates runtime dependencies.
Extra hosts require independent health, credentials and deployment evidence.

## Verification

Resolve each closed handler in a real service scope.
Confirm the request reaches the adapter once and that a rejected request never commits.

## Anti-Pattern

Selecting a host package for a domain project because a linked sample imports it.
