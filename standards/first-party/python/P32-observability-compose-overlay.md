---
id: P32
title: Python — Observability Compose Overlay
audience:
  - developer
  - code-review
languages:
  - python
technologies:
  - docker
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P32.py.txt
    kind: code
implements:
  - A35
  - A36
related:
  - C09
---
# Python — Observability Compose Overlay

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A35 · Alerting and Dashboards](../architecture/A35-alerting-and-dashboards.md)
- [A36 · Local Observability Stack](../architecture/A36-local-observability-stack.md)
- [C09 · Observability Checklist](../common/C09-observability-checklist.md)
- [P13 · JSON Logging with Context Variables](P13-logging-json-contextvars.md)

Compose optionally starts a Python monitoring stack.

## Implementation Rules

1. Keep monitoring in a separate Compose overlay.
2. Configure the OTLP endpoint with service DNS, a compatible protocol
   and JSON logging.
3. Register Prometheus scrape targets for the actual metrics ports.
4. Mount platform and service rules separately.

## Good Example

Connect Loki and Tempo through a derived trace field in Grafana.
Keep service labels consistent between instrumented hosts and alert
selectors.
Do not expose storage or collectors on public interfaces by default.

[View Python example for P32](references/P32.py.txt)

### Missing local telemetry

#### Arrange

Start the application and collector on the same development network.
Send a request with a known trace ID.

#### Exercise the boundary

Check exporter address, receiver protocol and backend ingestion in
order.
Query the backend directly before changing a dashboard.

#### Inspect the outcome

Restore one broken hop and repeat with a fresh ID.
Confirm that disabling the overlay leaves the application usable.

### A35 · Alerting and Dashboards

Use traffic, failures, duration and saturation on the first dashboard.
Link slow requests to traces and queue age to consumer throughput.
Detect a missing scrape separately from a healthy zero error count.

Simulate one failed scrape, a sustained error increase and an old dead
letter.
Confirm each condition has a distinct diagnosis and recovery signal.

### A36 · Local Observability Stack

Publish only the operator UI by default.
Use service DNS inside the network and separate storage prefixes.
Configure the Loki derived field to open the matching Tempo trace.

Start the base stack alone, then start the overlay.
Trigger one application operation and locate its log, span and counter
without copying a credential into the dashboard.

### Review against A35

Map each SLO to a signal, alert condition, observation window, owner and
runbook.
Keep reusable platform checks separate from service-specific lag rules.

Long windows suppress noise but delay detection.
Pair fast and slow burn signals.

## Anti-Pattern

Using localhost for a collector that runs in another container.

## Verification

Start the base stack without telemetry, then enable the overlay.
Check all expected targets, trigger an application request and follow
the log to its trace and the corresponding counter change.
