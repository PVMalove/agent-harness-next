---
id: EV01
title: Envoy Outlier Detection
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [envoy]
tier: production
maturity: theory-only
evidence: []
related: [SD02, T10]
---
# Envoy Outlier Detection

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Temporarily eject a failing upstream host from an
Envoy cluster.

### Related mechanisms

- [SD02 · Cascading Failure and Retry Amplification](../../system-design/SD02-cascading-failure-and-retry-amplification.md)
- [T10 · Envoy Upstream Circuit Breaking and Pool Limits](../T10-envoy-upstream-circuit-breaking-and-pool-limits.md)

## Normative Rules

- Separate local transport failures from upstream
  responses when needed.
- Set ejection thresholds against observed traffic.
- Check remaining capacity before raising the
  ejection limit.

## Boundary Constraints

Detection runs from each proxy's observations.

Ejection limits can prevent removal of a suspect
host.

Small pools need explicit failure testing.

## Example

```text
outlier_detection:
  consecutive_5xx: 5
  interval: 10s
  base_ejection_time: 30s
  max_ejection_percent: 25
```

Inject repeated server errors on one of four test
hosts.

Observe detected and enforced ejections
independently.

Compare traffic on the three remaining hosts.

### Decision table

| Observation | Action |
| --- | --- |
| One host repeatedly fails | Check enforced ejections |
| Failures span all hosts | Limit load and inspect shared dependencies |

### Operational response

Check ejection overflow, retries and active health
checks.

Restore the failing dependency before tightening
detection or speeding up readmission.

## Trade-offs

Fast ejection protects callers from a bad host but
can amplify overload when failures affect the entire
fleet.

## Verification Signals

Restore healthy responses and observe the host
rejoin.

Measure request latency and load redistribution
during the full cycle.

### Technical reference

[Envoy Outlier Detection — www.envoyproxy.io](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/outlier)

## Anti-Patterns

Treating every application rejection as evidence of a
broken host.
