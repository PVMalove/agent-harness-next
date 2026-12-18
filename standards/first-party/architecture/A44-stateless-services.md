---
id: A44
title: Stateless Services
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related:
  - A39
---
# Stateless Services

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A39 · Caching Strategy](A39-caching-strategy.md)

Any healthy replica can receive the next request.

- [DB04 · SQLite WAL and Single-Writer Capacity](databases/sql/DB04-sqlite-wal-and-single-writer-capacity.md)

## Normative Rules

1. Inventory every value needed after a restart.
2. Externalize business progress, user sessions, dialogue state and
   upload metadata.
3. Treat per-process data as disposable unless a coordination protocol
   protects it.

## Boundary Constraints

In a scaled webhook service, route any arrival to any replica and
deduplicate durably.
If a provider has one polling cursor, give it a single owner and keep
downstream processing independent.

## Example

```text
replica A -> persist upload_id and part 1 -> object store
replica B -> read upload_id and append part 2 -> object store
```

### Requests crossing replicas

#### Arrange

Create a session on instance A.
Route the next authenticated request to instance B without sticky
routing.

#### Exercise the boundary

Terminate A and repeat the request on a fresh instance.
Compare session validation, key material and any pending workflow state.

#### Inspect the outcome

A replacement instance can resume from the declared shared state.
Per-process caches may be cold without changing the authorization
decision.

### A39 · Caching Strategy

Use cache-aside for bounded read projections.
A Redis timeout, malformed value or failed fill permits a controlled
origin read only within its concurrency quota.
A failed session lookup cannot establish identity.
Never introduce a silent in-process substitute.

Disable Redis and drive more misses than the origin budget.
Verify bounded parallel reads, a controlled 503 on saturation and denied
access for unresolved sessions.

### Design review

Store sessions, dialogue state and durable files outside the process.
Rebuild local caches from an authoritative source.

Local memory may hold disposable hints.
A business transition must survive a replica replacement.

Start an upload on one replica and complete it on another after
terminating the first.

## Trade-offs

External storage adds a dependency but permits horizontal scaling
without affinity.

## Verification Signals

Replace the accepting replica after acknowledgement.
Continue the workflow on a different node.
Confirm that an in-memory cache loss cannot reverse a committed
transition.

## Anti-Patterns

Relying on sticky sessions to preserve a cart.
