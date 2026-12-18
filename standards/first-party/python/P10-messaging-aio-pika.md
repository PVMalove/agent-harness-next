---
id: P10
title: Python — Messaging with aio-pika
audience: [developer, code-review]
languages: [python]
technologies: [rabbitmq]
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P10.py.txt
    kind: code
implements: [A10, A12, A23]
related: [C06]
---
# Python — Messaging with aio-pika

## Scope

aio-pika sends durable commands.

## Implementation Rules

1. Declare durable queues and exchanges at host startup.
2. Publish persistent messages with mandatory routing and publisher confirms.
3. Acknowledge a consumer only after its transaction commits.

## Good Example

[View Python example for P10](references/P10.py.txt)

## Anti-Pattern

Turning off confirms and marking the outbox sent immediately after scheduling a coroutine.

## Verification

Remove a binding from a test exchange and verify a return leaves the row pending. Kill a consumer before ACK and check inbox deduplication.
