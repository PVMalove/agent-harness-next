---
id: A14
title: Service Security
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A14.py.txt
    kind: code
related: [A64]
---
# Service Security

## Scope

A user request crosses a service boundary.

## Normative Rules

1. Authenticate the caller and the calling service.
2. Authorize the action against the resource owner and tenant on each protected operation.

## Boundary Constraints

Only trusted identity middleware can construct actor context. Reject missing or invalid proof.

## Example

[View Python example for A14](references/A14.py.txt)

## Trade-offs

Local verification avoids a remote lookup but requires key refresh and a revocation policy.

## Verification Signals

Replay a valid tenant A request against tenant B data. Confirm denial before a write.

## Anti-Patterns

Trusting a public X-User-Id header.
