---
id: S19
title: C# — EF Core Outbox and Inbox
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S19.cs.txt
    kind: code
implements: [A10]
related: [C06]
---
# C# — EF Core Outbox and Inbox

## Scope

An EF Core relay publishes staged records.

## Implementation Rules

1. Commit inbox uniqueness, business state and outgoing events together.
2. Use a leased outbox to claim work and confirm only successfully delivered IDs with the current lease.

## Good Example

[View C# example for S19](references/S19.cs.txt)

## Anti-Pattern

Marking an entire lease successful after only the first publish.

## Verification

Fail the second publish and expire the lease. Verify the first stays complete and a late worker cannot mark a new owner’s rows.
