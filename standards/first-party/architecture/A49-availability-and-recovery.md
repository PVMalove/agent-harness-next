---
id: A49
title: Availability and Recovery
audience: [architect, code-review]
languages: [any]
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A48]
---
# Availability and Recovery

## Scope

A service needs a tested recovery plan.

## Normative Rules

1. Specify maximum data loss as RPO and recovery time as RTO.
2. Select independent backups and failure domains accordingly.

## Boundary Constraints

Replication cannot replace restore tests. Name who can restore credentials, data and routing.

## Example

```yaml
orders:
  rpo_minutes: 5
  rto_minutes: 30
  exercise: restore_to_isolated_cluster
```

## Trade-offs

Extra zones reduce correlated loss but increase cost and replication latency.

## Verification Signals

Restore into an isolated environment. Measure missing transactions and time to first valid request against both targets.

## Anti-Patterns

Claiming four nines without checking the monthly downtime budget or restore time.
