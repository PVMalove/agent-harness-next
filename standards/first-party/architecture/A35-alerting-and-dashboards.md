---
id: A35
title: Alerting and Dashboards
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related:
  - A48
---
# Alerting and Dashboards

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [OB03 · Multiwindow SLO Burn Rate Alerts](observability/OB03-multiwindow-slo-burn-rate-alerts.md)
- [A48 · Service-Level Objectives](A48-service-level-objectives.md)

An operator must detect and diagnose service degradation.

- [MT01 · Prometheus Recording Rules](observability/prometheus/MT01-prometheus-recording-rules.md)
- [MT02 · Prometheus Alert State and Label Identity](observability/prometheus/MT02-prometheus-alert-state-and-label-identity.md)

## Normative Rules

1. Map each SLO to a signal, alert condition, observation window, owner
   and runbook.
2. Keep reusable platform checks separate from service-specific lag
   rules.

## Boundary Constraints

Use traffic, failures, duration and saturation on the first dashboard.
Link slow requests to traces and queue age to consumer throughput.
Detect a missing scrape separately from a healthy zero error count.

## Example

```yaml
alert: OrdersOutboxDelayed
expr: max(orders_outbox_oldest_seconds) > 120
for: 5m
labels: {team: orders}
annotations: {runbook: "runbooks/orders-relay"}
```

### Paging on user impact

#### Arrange

Select an actual service objective and reproduce a short spike followed
by sustained failures using recorded metrics.

#### Exercise the boundary

Evaluate alert expressions over both windows.
Follow the notification to the dashboard scoped to the affected route
and environment.

#### Inspect the outcome

Check that the sustained incident reaches its owner and recovery clears
it.
Treat absent telemetry separately from a successful interval.

### S29 · C# — Observability Compose Overlay .NET

Attach the collector through an optional Compose overlay.
Use container DNS for exporter endpoints and match transport protocols.
Keep local observability settings independent of production credentials.

### P32 · Python — Observability Compose Overlay

Keep monitoring in a separate Compose overlay.
Configure the OTLP endpoint with service DNS, a compatible protocol and
JSON logging.
Register Prometheus scrape targets for the actual metrics ports.
Mount platform and service rules separately.

### P37 · Python — SLO PromQL Rules

Define each alert from a named SLI and window.
Apply rate to each counter before summing.
For a classic latency histogram retain le and the service dimension
before histogram_quantile.
Compute the error ratio from the same eligible population and window.

## Trade-offs

Long windows suppress noise but delay detection.
Pair fast and slow burn signals.

## Verification Signals

Simulate one failed scrape, a sustained error increase and an old dead
letter.
Confirm each condition has a distinct diagnosis and recovery signal.

## Anti-Patterns

Paging on every isolated retry.
