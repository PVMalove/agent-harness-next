---
id: S47
title: C# — Kafka Delivery with Confluent.Kafka
audience: [developer, code-review]
languages: [csharp]
technologies: [kafka]
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S47.cs.txt
    kind: code
implements: [A59, A10]
related: [C06]
---
# C# — Kafka Delivery with Confluent.Kafka

## Scope

Confluent.Kafka transports integration events.

## Implementation Rules

1. Reuse a lazily created producer.
2. Attach W3C headers and a stable partition key.
3. Disable automatic consumer commits and store the next offset only after durable effects.

## Good Example

[View C# example for S47](references/S47.cs.txt)

## Anti-Pattern

Advancing offsets after scheduling an unobserved task or dropping poison messages silently.

## Verification

Restart after local commit. Verify inbox deduplication, trace continuity and confirmed publication to a versioned .dlq.v1 topic before skipping bad input.
