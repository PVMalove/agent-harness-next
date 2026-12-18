---
id: OB03
title: Multiwindow SLO Burn Rate Alerts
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
  - A48
---
# Multiwindow SLO Burn Rate Alerts

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [OB04 · Latency Histograms and Fleet Percentiles](OB04-latency-histograms-and-fleet-percentiles.md)
- [DO02 · Canary Analysis and Release Decisions](../devops/DO02-canary-analysis-and-release-decisions.md)

A service has a request-based availability objective.
Page when current failures consume the budget rapidly
and create a lower-urgency action for sustained slower
consumption.

See [A48 · Service-Level Objectives](../A48-service-level-objectives.md).

- [MT01 · Prometheus Recording Rules](prometheus/MT01-prometheus-recording-rules.md)
- [MT02 · Prometheus Alert State and Label Identity](prometheus/MT02-prometheus-alert-state-and-label-identity.md)

## Normative Rules

- The service owner must define eligible requests,
  failed requests, target and compliance window.
- Compute a ratio of summed event rates for each
  window.
- Combine a long-window test with a short-window
  confirmation for the same scope.
- Route pages to an owner with a recovery procedure.

## Boundary Constraints

Burn rate equals the observed bad fraction divided by
the allowed bad fraction.
A zero denominator for request volume means there is no
traffic sample.
Detect missing instrumentation separately.
Low-volume operations may need synthetic probes or an
event-count condition.

## Example

```text
objective = 99.9 percent over 30 days
allowed bad fraction = 0.001
observed bad fraction = 0.0144 -> burn rate = 14.4
one hour at that rate consumes about 2 percent of budget
```

The estimate assumes uniform request volume across 720
hours.
For variable traffic calculate actual bad events
against the period allowance.
An illustrative fast page uses a one-hour and a
five-minute burn rate both above 14.4.
Choose thresholds from the desired intervention time.

### Failure exercise

Replay a brief spike, a sustained outage and a slow
leak.
Compute both windows with the same route and service
labels.
Remove the metric source in a separate run and verify
that silence cannot generate a false recovery message.

### Recovery and acceptance

Restore service and watch the short window clear while
the long window still reflects the incident.
Group duplicate notifications.
Keep a slower pair of windows for issues below the fast
threshold and test escalation independently.

## Trade-offs

Short windows detect problems quickly but fluctuate
with small samples.
Long windows improve precision but can keep alerts
active after recovery.
Multiple pairs require clear routing and deduplication.

## Verification Signals

- Check firing and clearing times against historical
  incidents.
- Verify that numerator events belong to the
  denominator population.
- Compare the remaining budget with an independent
  event count and check dashboard links from the
  notification.

### Technical reference

[Multiwindow SLO Burn Rate Alerts — source documentation](https://sre.google/workbook/alerting-on-slos/)

## Anti-Patterns

- Averaging per-instance percentages across unequal
  traffic volumes.
- Treating a missing time series as a zero error rate
  or copying thresholds without an objective.
