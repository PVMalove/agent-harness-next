---
id: A29
title: External Integrations
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A29.py.txt
    kind: code
related: [A45]
---
# External Integrations

## Scope

An external provider handles storage, speech or notifications.

## Normative Rules

1. Define a narrow port.
2. Translate provider payloads and errors and enforce a deadline on each attempt.

## Boundary Constraints

Keep credentials and SDK retry settings inside the adapter. Reconcile an unknown outcome before repeating a side effect.

## Example

[View Python example for A29](references/A29.py.txt)

## Trade-offs

An adapter costs mapping code but lets the application treat provider outages consistently.

## Verification Signals

Simulate a timeout after provider acceptance. Confirm that recovery cannot submit a duplicate job.

## Anti-Patterns

Retrying every provider exception in both SDK and handler.
