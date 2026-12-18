---
id: S10
title: C# — RabbitMQ Messaging
audience: [developer, code-review]
languages: [csharp]
technologies: [rabbitmq]
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S10.cs.txt
    kind: code
implements: [A10, A12, A23]
related: [C06]
---
# C# — RabbitMQ Messaging

## Scope

A RabbitMQ adapter publishes and consumes durable commands.

## Implementation Rules

1. Configure durable topology and persistent messages.
2. Wait for confirms and handle returns.
3. Acknowledge each delivery on its original channel only after the consumer commits.

## Good Example

[View C# example for S10](references/S10.cs.txt)

## Anti-Pattern

Sharing a channel across concurrent publishers without serialization or assuming confirms imply routing.

## Verification

Enable publisher confirmations and tracking on the test channel. Remove a binding and check a mandatory return leaves the event pending.
