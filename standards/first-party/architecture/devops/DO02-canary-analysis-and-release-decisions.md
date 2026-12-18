---
id: DO02
title: Canary Analysis and Release Decisions
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: []
tier: highload
maturity: theory-only
evidence: []
related:
  - A52
---
# Canary Analysis and Release Decisions

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [DO03 · Kubernetes Rolling Capacity and Rollback](DO03-kubernetes-rolling-capacity-and-rollback.md)
- [OB03 · Multiwindow SLO Burn Rate Alerts](../observability/OB03-multiwindow-slo-burn-rate-alerts.md)
- [OB04 · Latency Histograms and Fleet Percentiles](../observability/OB04-latency-histograms-and-fleet-percentiles.md)

A release changes a request path with enough traffic
to compare a limited candidate population with a
concurrent control.
Define how release automation detects harm before
broad rollout.

See [A52 · Load and Capacity Testing](../A52-load-and-capacity-testing.md).

## Normative Rules

- The release owner must define eligible traffic,
  minimum sample counts, observation windows and stop
  conditions before rollout.
- The router must keep related operations in the
  intended cohort.
- Compare errors, latency and useful business
  completions for equivalent traffic.

## Boundary Constraints

A small canary can hide regional or tenant-specific
regressions.
Keep cohort labels bounded and separate by revision.
When a change affects shared storage, the control can
degrade too.
Compare both cohorts with the service objective and
historical baseline.

## Example

```text
candidate = 30 errors in 3000 eligible requests
control = 90 errors in 90000 eligible requests
candidate rate = 1 percent, control rate = 0.1 percent
```

The candidate has fewer errors in absolute terms but
ten times the observed rate.
Check uncertainty and traffic mix before drawing a
causal conclusion.
Use a predeclared policy for severe failures that
warrant an immediate stop.

### Failure exercise

Inject a defect limited to one route on the
candidate.
Repeat with a telemetry gap and a low-volume window.
Check whether retries from the candidate spill into
the control and distort the comparison.

### Recovery and acceptance

Stop progression when evidence is missing.
Route traffic back to the last healthy digest if the
stop condition fires.
Drain work started on the candidate and inspect
records written with the newer schema before retiring
it.

## Trade-offs

Longer observation detects rare failures but
increases exposure and delays delivery.
A small cohort reduces immediate impact but may never
exercise a critical path.
Add synthetic checks for rare irreversible
operations.

## Verification Signals

- Record cohort counts, confidence limits or decision
  thresholds, service objectives and the release
  decision.
- Verify that evaluation pauses on missing data.
- Compare recovery time with the release rollback
  objective.

### Technical reference

[Canary Analysis and Release Decisions — source documentation](https://sre.google/workbook/canarying-releases/)

## Anti-Patterns

- Promoting after a green health endpoint alone.
- Comparing raw error totals across unequal traffic
  volumes or changing the threshold after seeing the
  result.
