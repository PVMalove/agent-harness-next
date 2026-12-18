---
id: A39
title: Caching Strategy
audience: [architect, code-review]
languages: [any]
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A39.py.txt
    kind: code
related: [A50]
---
# Caching Strategy

## Scope

Repeated reads justify caching a derived view.

## Normative Rules

1. Define a scoped cache key, finite TTL and invalidation owner.
2. Bound origin concurrency during a Redis outage.

## Boundary Constraints

Allow bypass for reconstructible reads only. If session validation fails, deny access and report unavailability.

## Example

[View Python example for A39](references/A39.py.txt)

## Trade-offs

Short TTL limits staleness but increases origin traffic. A hidden memory fallback creates inconsistent nodes.

## Verification Signals

Disable Redis under load. Confirm bounded origin requests and no accepted unverified sessions.

## Anti-Patterns

Treating an unavailable session store as an anonymous success.
