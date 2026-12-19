---
id: MT02
title: Prometheus Alert State and Label Identity
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [prometheus]
tier: production
maturity: theory-only
evidence: []
related: [MT01, OB03, A35]
---
# Prometheus Alert State and Label Identity

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Convert a stable metric condition into an actionable alert.
Define which label set identifies the affected service and which
values belong only in the notification text.

### Related mechanisms

- [MT01 · Prometheus Recording Rules](MT01-prometheus-recording-rules.md)
- [OB03 · Multiwindow SLO Burn Rate Alerts](../OB03-multiwindow-slo-burn-rate-alerts.md)
- [A35 · Alerting and Dashboards](../../A35-alerting-and-dashboards.md)

## Normative Rules

- Use a bounded identity for every alert instance.
- Keep volatile measurements in annotations.
- Select a pending duration using the rule evaluation interval and
  required detection time.
- Specify a separate policy for missing telemetry.

## Boundary Constraints

An expression creates an instance for each returned label set.
The condition must persist for that instance through the configured
for interval.
A changing label can create a new pending instance on every
evaluation.
An absent result does not prove recovery.

## Example

```yaml
groups:
  - name: delivery
    interval: 30s
    rules:
      - alert: DeliveryBacklogOld
        expr: max by (service) (oldest_pending_seconds) > 300
        for: 5m
        labels: {severity: page}
        annotations:
          summary: 'Oldest pending age is {{ $value }} seconds'
```

The example assumes the gauge reports zero for a healthy empty
queue.
The five-minute pending period starts when the evaluated age first
exceeds the threshold.
Account for both delays when comparing with the intervention
deadline.

### Diagnostics

Inspect pending and firing instances at successive evaluation
timestamps.
Remove one source and observe aggregation over the remaining series.
Test a completely absent service with an independent inventory or
heartbeat check.

### Operational response

If alerts flap, identify whether input noise, label churn or
intermittent scrape loss caused the transition.
Adjust timing only after preserving detection requirements.
Verify notification routing separately from expression evaluation.

## Trade-offs

Long pending periods suppress short spikes but delay response.
Aggregating by service reduces noise and can hide which partition
needs repair.
Preserve drill-down labels in the linked dashboard.

## Verification Signals

- Use promtool test rules for threshold equality, sustained breach,
  a brief reset and missing input.
- Check expected labels and annotations.
- Verify that recovery reaches the same notification group.

### Reference

[Prometheus Alert State and Label Identity — technical documentation](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/)

## Anti-Patterns

- Putting the current error count in a label.
- Treating notification silence as evidence that the queue drained.
