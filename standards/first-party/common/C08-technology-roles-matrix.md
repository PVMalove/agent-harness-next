---
id: C08
title: Technology Roles Matrix
audience: [architect, developer, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
implements: [A21, A53, A65]
---
# Technology Roles Matrix

## Scope

A design introduces a storage or transport dependency.

## Implementation Rules

1. Assign one authoritative owner and one recovery path per data set.
2. Record retention, ordering and permissible loss.

## Good Example

PostgreSQL or SQL Server owns transactions. MongoDB serves projections and OpenSearch serves search. Redis stores expiring views, RabbitMQ routes jobs, Kafka retains ordered partitions and S3 stores object bytes. Use gRPC for bounded calls and WebSocket for hints.

```text
product revision 42 -> PostgreSQL -> outbox -> Kafka
Kafka -> product view in MongoDB
Kafka -> search document in OpenSearch
Redis key: product:tenant7:93:v42
```

## Anti-Pattern

Treating cache eviction as a business delete or a broker acknowledgement as a database commit.

## Verification

Remove each derived store in a test environment. Identify the rebuild source and verify that the owner still enforces invariants.
