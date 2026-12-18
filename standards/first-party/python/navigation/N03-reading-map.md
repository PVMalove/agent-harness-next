---
id: N03
title: Python Implementation Reading Map
audience:
  - architect
  - developer
  - code-review
languages: [python]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/1548
    kind: spec
implements: [A03]
---
# Python Implementation Reading Map

## Scope

[N05 · Database and Infrastructure Operations](../../architecture/navigation/N05-reading-map.md)

Trace Python behavior from the installed package through the composition
root to the owning adapter.
Use this map when translating an architectural constraint into a Python
change.

## Implementation Rules

Locate the workspace member and actual entry point first.
Select the handler and read its declared ports before opening provider
examples.
Check lifetime and cancellation at every asynchronous handoff.

Follow the architecture links in each article for the cross-language
contract.
Use the implementation that matches the project's installed dependencies.
Keep theory-only patterns separate from verified conventions and test
them before adoption.

## Good Example

For an HTTP write read P08, P20 and P04.
Follow P06 for the transaction and P19 for committed delivery.
Use P29 only when context crosses the asynchronous boundary.

### Workspace and dependency direction

- [P01 · Project Layout](../P01-project-layout.md) · [P09 · Composition with Dependency Injector](../P09-di-dependency-injector.md)
- [P12 · Configuration with Pydantic Settings](../P12-settings-pydantic-settings.md) · [P16 · Hexagonal Ports](../P16-hexagonal-ports-python.md)

### Domain values and results

- [P02 · Domain Entities](../P02-domain-entities.md) · [P03 · Result Type](../P03-result-type.md)
- [P04 · Commands, Queries and Handlers](../P04-commands-queries-handlers.md)

### HTTP requests and authenticated context

- [P08 · FastAPI Adapters](../P08-fastapi-adapters.md) · [P20 · Input Validation with Pydantic](../P20-pydantic-dto-validation.md)
- [P25 · Request Context Middleware](../P25-request-context-middleware.md)

### Storage and migrations

- [P05 · Asynchronous SQLAlchemy Mapping](../P05-sqlalchemy-orm.md) · [P06 · Unit of Work with SQLAlchemy](../P06-unit-of-work-sqlalchemy.md)
- [P07 · Alembic Migrations](../P07-migrations-alembic.md) · [P17 · PostgreSQL with asyncpg](../P17-postgresql-asyncpg.md)
- [P41 · SQLAlchemy Read Replicas](../P41-sqlalchemy-read-replicas.md) · [P42 · Shard Routing with SQLAlchemy](../P42-sharding-sqlalchemy.md)

### Workers and reliable delivery

- [P10 · Messaging with aio-pika](../P10-messaging-aio-pika.md) · [P11 · Background Workers](../P11-background-workers.md)
- [P18 · Redis Streams with redis-py](../P18-redis-py-asyncio.md) · [P19 · SQLAlchemy Outbox and Inbox](../P19-outbox-inbox-sqlalchemy.md)
- [P34 · RabbitMQ Retry Ladder](../P34-rabbitmq-retry-ladder.md) · [P43 · Kafka Consumers and Offsets](../P43-kafka-python-client.md)

### Provider adapters

- [P22 · Telegram Updates with aiogram](../P22-telegram-aiogram.md) · [P23 · S3 Object Storage](../P23-object-storage-s3-client.md)
- [P24 · Speech Recognition with Whisper](../P24-stt-whisper-adapter.md) · [P33 · HTTPX Timeouts and Retries](../P33-httpx-timeouts-and-retries.md)

### Caching and isolation

- [P35 · Cache-Aside with Redis](../P35-redis-cache-aside.md) · [P38 · Circuit Breaker](../P38-circuit-breaker-python.md)
- [P39 · Bulkheads with asyncio](../P39-bulkhead-asyncio.md) · [P40 · Redis Cache Stampede Protection](../P40-cache-stampede-redis.md)

### Logging, metrics and trace context

- [P13 · JSON Logging with Context Variables](../P13-logging-json-contextvars.md) · [P26 · OpenTelemetry](../P26-opentelemetry-python.md)
- [P27 · FastAPI Metrics with prometheus_client](../P27-prometheus-client-fastapi.md) · [P28 · SQLAlchemy Database Metrics](../P28-sqlalchemy-db-metrics.md)
- [P29 · Outbox Trace Context](../P29-outbox-trace-context-python.md) · [P30 · Health Endpoints FastAPI](../P30-health-endpoints-fastapi.md)
- [P31 · Observability Tests](../P31-observability-tests.md) · [P32 · Observability Compose Overlay](../P32-observability-compose-overlay.md)

### Validation and operations

- [P14 · Service Tests with pytest](../P14-testing-pytest.md) · [P15 · Quality Gate](../P15-quality-gate.md)
- [P21 · Service Roles in Docker Compose](../P21-docker-compose-python-services.md) · [P36 · Locust Load Tests](../P36-locust-load-tests.md)
- [P37 · SLO PromQL Rules](../P37-slo-promql-rules.md) · [P44 · Service Deployment on Kubernetes](../P44-kubernetes-python-services.md)
- [N01 · System Design Reading Map](../../architecture/navigation/N01-reading-map.md) · [N02 · Technology and Operations Reading Map](../../architecture/navigation/N02-reading-map.md)

A narrow test fixture speeds iteration but can miss container wiring and
cleanup.
Pair a handler test with one application startup and shutdown check.

## Verification

Resolve the handler through the production container and verify one
commit.
Cancel an in-flight call and inspect session cleanup.
Run a package import from outside the checkout.

## Anti-Pattern

Copying a blocking SDK call into an async handler without a concurrency
limit.
