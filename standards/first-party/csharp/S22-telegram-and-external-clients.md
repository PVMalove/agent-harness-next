---
id: S22
title: C# — Telegram and External Clients
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S22.cs.txt
    kind: code
implements: [A29]
related: [C06]
---
# C# — Telegram and External Clients

## Scope

A typed HTTP client sends notifications to Telegram or another provider.

## Implementation Rules

1. Register a typed client with IHttpClientFactory and bound timeouts.
2. Keep credentials in the adapter and redact sensitive URI components.
3. Reconcile ambiguous sends.

## Good Example

[View C# example for S22](references/S22.cs.txt)

## Anti-Pattern

Logging a bot token embedded in the request URI or repeating a send after an ambiguous timeout.

## Verification

Use a fake HttpMessageHandler to return a 429, cancellation and connection loss. Check retry advice, redaction and duplicate protection.
