---
id: A61
title: BFF and Client Edge
audience: [architect, code-review]
languages: [any]
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A61.py.txt
    kind: code
related: [A51]
---
# BFF and Client Edge

## Scope

Web and native clients need different representations or credentials.

## Normative Rules

1. Aggregate reads within one deadline.
2. Limit additional retry traffic to 5% of original calls in the specified window.

## Boundary Constraints

Use protected cookies, CSRF checks and authenticated session encryption for web clients. Validate native bearer tokens separately.

## Example

[View Python example for A61](references/A61.py.txt)

## Trade-offs

Client-specific edges reduce round trips but duplicate compatibility work.

## Verification Signals

For 200 original calls, allow at most 10 retries. Reject a cookie mutation without CSRF proof.

## Anti-Patterns

Embedding order pricing policy in the storefront aggregator.
