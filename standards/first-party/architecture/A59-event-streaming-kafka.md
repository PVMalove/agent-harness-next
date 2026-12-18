---
id: A59
title: Event Streaming with Kafka
audience: [architect, code-review]
languages: [any]
technologies: [kafka]
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A10]
---
# Event Streaming with Kafka

## Scope

Independent consumers replay an ordered event history.

## Normative Rules

1. Key Kafka records by ordering unit.
2. Commit the next offset only after durable processing of the contiguous prefix.

## Boundary Constraints

Carry W3C trace headers. Persist poison records and source coordinates in a versioned dead-letter topic before advancing.

## Example

```text
partition 2: 10 committed, 11 in flight, 12 committed
safe next offset: 11
after 11 commits: 13
```

## Trade-offs

More partitions increase parallelism but preserve order only within each partition.

## Verification Signals

Crash after processing offset 12 and before committing 13. Replay must preserve one business effect.

## Anti-Patterns

Committing the highest completed offset across a gap.
