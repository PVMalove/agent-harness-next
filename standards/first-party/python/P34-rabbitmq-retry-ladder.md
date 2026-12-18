---
id: P34
title: Python — RabbitMQ Retry Ladder
audience: [developer, code-review]
languages: [python]
technologies: [rabbitmq]
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P34.py.txt
    kind: code
implements: [A45, A23]
related: [C06]
---
# Python — RabbitMQ Retry Ladder

## Scope

A RabbitMQ consumer delays transient failures.

## Implementation Rules

1. Route failures through bounded TTL queues with a dead-letter exchange back to work.
2. Count relevant x-death entries and direct permanent failures to the final DLQ.

## Good Example

[View Python example for P34](references/P34.py.txt)

## Anti-Pattern

Calling reject(requeue=True) on every failure and creating a hot loop.

## Verification

Check routing keys and queue policies. Use reject(requeue=False) only with the intended dead-letter route. Confirm a poison message reaches the DLQ once.
