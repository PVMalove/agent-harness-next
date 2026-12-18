---
id: A23
title: Reliable Delivery with RabbitMQ
audience: [architect, code-review]
languages: [any]
technologies: [rabbitmq]
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A10]
---
# Reliable Delivery with RabbitMQ

## Scope

A broker transports commands that must survive restart.

## Normative Rules

1. Declare durable RabbitMQ topology.
2. Publish persistent messages with confirms and handle mandatory returns.

## Boundary Constraints

A confirm cannot prove that a queue accepted an unroutable message. Acknowledge consumption after commit.

## Example

```text
publish mandatory -> returned -> keep pending and alert
publish mandatory -> routed and confirmed -> mark delivered
consume -> commit inbox and effect -> ACK
```

## Trade-offs

Confirmation batches improve throughput but increase outstanding delivery state.

## Verification Signals

Remove the binding and publish a mandatory command. The relay must retain the returned item.

## Anti-Patterns

Treating a successful socket write as delivery.
