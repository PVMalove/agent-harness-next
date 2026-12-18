---
id: C12
title: Common Design Mistakes
audience: [architect, developer, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
implements: [A18, A43]
---
# Common Design Mistakes

## Scope

A design proposes shortcuts or speculative infrastructure.

## Implementation Rules

1. Identify a measurable trigger, the affected boundary and a simpler design.
2. Preserve a seam for the next change.

## Good Example

Keep a local read query behind a projection port. Record the lag and latency limits that would justify a separate read store.

```yaml
baseline: single_store
trigger: p99_above_250ms_after_index_tuning
experiment: separate_read_projection
rollback: route_reads_to_primary
```

## Anti-Pattern

Adding shards before measuring contention or promising later optimization while exposing unbounded lists.

## Verification

Ask how the design behaves at ten times normal demand and during a dependency outage. Test the first predicted bottleneck.
