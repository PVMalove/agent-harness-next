---
id: S18
title: C# — Redis Streams with StackExchange.Redis
audience: [developer, code-review]
languages: [csharp]
technologies: [redis]
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S18.cs.txt
    kind: code
implements: [A22]
related: [C06]
---
# C# — Redis Streams with StackExchange.Redis

## Scope

A .NET process uses StackExchange.Redis.

## Implementation Rules

1. Share a ConnectionMultiplexer per connection configuration.
2. Process Streams through a consumer group and acknowledge only after persistence.
3. Use Pub/Sub for disposable notifications.

## Good Example

[View C# example for S18](references/S18.cs.txt)

## Anti-Pattern

Connecting for every request or treating a Pub/Sub channel as recoverable history.

## Verification

Disconnect after persistence, reclaim pending entries and verify inbox deduplication. Check multiplexer reuse across scopes.
