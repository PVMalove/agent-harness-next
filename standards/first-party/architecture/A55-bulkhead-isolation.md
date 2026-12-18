---
id: A55
title: Bulkhead Isolation
audience: [architect, code-review]
languages: [any]
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A54]
---
# Bulkhead Isolation

## Scope

Slow work on one dependency can starve unrelated traffic.

## Normative Rules

1. Allocate independent concurrency limits and bounded queues per dependency.
2. Reject excess work early with a controlled 503.

## Boundary Constraints

Separate worker hosts and connection pools when shared capacity defeats isolation. Release permits on cancellation.

## Example

```yaml
search: {max_in_flight: 8, queue: 0, on_full: 503}
checkout: {max_in_flight: 24, queue: 4, on_full: 503}
```

## Trade-offs

Reserved capacity protects critical traffic but can sit idle.

## Verification Signals

Stall search until its quota fills. Check that order writes still meet their latency objective.

## Anti-Patterns

Sharing an unlimited queue across every backend.
