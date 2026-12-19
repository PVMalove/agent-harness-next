---
id: MT01
title: Prometheus Recording Rules
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [prometheus]
tier: production
maturity: theory-only
evidence: []
related: [OB04, MT02, A33]
---
# Prometheus Recording Rules

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Precompute an expensive metric expression reused by dashboards
and alerts.
Define the output labels and window as a stable interface so
consumers can aggregate the result correctly.

### Related mechanisms

- [OB04 · Latency Histograms and Fleet Percentiles](../OB04-latency-histograms-and-fleet-percentiles.md)
- [MT02 · Prometheus Alert State and Label Identity](MT02-prometheus-alert-state-and-label-identity.md)
- [A33 · Metrics and Cardinality](../../A33-metrics-and-cardinality.md)

## Normative Rules

- Apply rate to each counter before aggregating.
- Retain only dimensions needed by downstream queries.
- Record additive components separately for ratios.
- Choose an evaluation interval appropriate to the scrape
  interval and acceptable delay.

## Boundary Constraints

A recorded series contains evaluated samples.
It cannot recover labels removed by aggregation.
Changing the window or units under an existing name changes every
consumer.
Rules in the same group run sequentially at one evaluation time.

## Example

```yaml
groups:
  - name: service_requests
    interval: 30s
    rules:
      - record: service:http_requests:rate5m
        expr: sum by (service) (rate(http_requests_total[5m]))
      - record: service:http_errors:rate5m
        expr: sum by (service) (rate(http_requests_total{outcome="error"}[5m]))
```

The source exports a bounded outcome label and a stable service
identity.
Divide the error rate by the request rate only after grouping to
the desired population.
Preinitialize known outcomes or define a deliberate
missing-series policy.

### Diagnostics

Compare the raw expression and recorded value at aligned
timestamps.
Inspect group evaluation duration, failed evaluations and missing
samples.
Check whether a large group exceeds its interval and skips work.

### Operational response

Introduce a new rule name for incompatible changes.
Run both definitions long enough to compare output, migrate
consumers and retire the old series deliberately.
Restore the prior rule file if evaluation load becomes excessive.

## Trade-offs

Recording reduces repeated query cost but adds ingestion, storage
and evaluation delay.
Too many output labels can create more work than the original
query.

## Verification Signals

- Run promtool check rules on the file and test rules with fixed
  input series.
- Include counter resets, unequal traffic, an absent error series
  and a missing scrape.
- Verify labels and units at each consumer.

### Reference

[Prometheus Recording Rules — technical documentation](https://prometheus.io/docs/prometheus/latest/configuration/recording_rules/)

## Anti-Patterns

- Averaging per-instance percentages.
- Recording a service aggregate while leaving raw request IDs in
  the output.
