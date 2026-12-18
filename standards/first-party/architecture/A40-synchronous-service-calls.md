---
id: A40
title: Synchronous Service Calls
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A40.py.txt
    kind: code
related: [A45]
---
# Synchronous Service Calls

## Scope

A remote response is necessary before a caller can finish.

## Normative Rules

1. Publish a versioned HTTP or gRPC contract.
2. Propagate cancellation and allocate each hop less time than the remaining deadline.

## Boundary Constraints

Only one layer can retry safe calls. Map transport failure separately from a business rejection.

## Example

[View Python example for A40](references/A40.py.txt)

## Trade-offs

A synchronous answer simplifies sequencing but couples latency and availability.

## Verification Signals

Delay the downstream beyond its allowance. The caller must return a controlled failure before its own deadline.

## Anti-Patterns

Adding an unbounded chain of synchronous lookups to a list endpoint.
