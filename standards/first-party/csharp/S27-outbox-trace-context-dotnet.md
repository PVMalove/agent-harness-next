---
id: S27
title: C# — Outbox Trace Context .NET
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S27.cs.txt
    kind: code
implements: [A32]
related: [C09]
---
# C# — Outbox Trace Context .NET

## Scope

A .NET outbox publishes after the request scope ends.

## Implementation Rules

1. Capture W3C traceparent and tracestate when staging the event.
2. Parse the carrier before starting a producer Activity and inject its context into outgoing headers.
3. Extract it at consume time.

## Good Example

[View C# example for S27](references/S27.cs.txt)

## Anti-Pattern

Reading Activity.Current during a later relay cycle and assuming it belongs to the original command.

## Verification

Restart the relay, attach an ActivityListener and compare trace IDs. Repeat without a listener and verify delivery still occurs.
