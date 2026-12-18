---
id: A45
title: Resilience Patterns
audience: [architect, code-review]
languages: [any]
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A45.py.txt
    kind: code
related: [A54]
---
# Resilience Patterns

## Scope

A dependency becomes slow or intermittently unavailable.

## Normative Rules

1. Enforce an overall deadline.
2. Limit attempts and apply capped exponential backoff with jitter only to safe operations.

## Boundary Constraints

A fallback must preserve authorization and consistency. Report failure when a safe substitute is unavailable.

## Example

[View Python example for A45](references/A45.py.txt)

## Trade-offs

Retries hide short outages but multiply load during sustained failure.

## Verification Signals

Hold the dependency down and count attempts across layers. Check total time and concurrent calls against budget.

## Anti-Patterns

Retrying an ambiguous charge with a new payment key.
