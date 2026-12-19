---
id: S29
title: C# — Observability Compose Overlay .NET
audience:
  - developer
  - code-review
languages:
  - csharp
technologies:
  - docker
  - lgtm
tier: production
maturity: reference
evidence:
  - repo: agent-harness-next
    path: standards/first-party/csharp/references/S29.cs.txt
    kind: code
implements:
  - A35
  - A36
related:
  - C09
---
# C# — Observability Compose Overlay .NET

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A35 · Alerting and Dashboards](../architecture/A35-alerting-and-dashboards.md)
- [A36 · Local Observability Stack](../architecture/A36-local-observability-stack.md)
- [S13 · Structured Logging with Serilog](S13-logging-serilog.md)
- [C09 · Observability Checklist](../common/C09-observability-checklist.md)

A .NET service joins the shared monitoring overlay.

## Implementation Rules

1. Attach the collector through an optional Compose overlay.
2. Use container DNS for exporter endpoints and match transport
   protocols.
3. Keep local observability settings independent of production
   credentials.

## Good Example

Send one request through the API and follow its resource name from
collector output to the trace backend.
Check scrape targets separately from OTLP export.

[View C# example for S29](references/S29.cs.txt)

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

Configuring the collector address as localhost from a separate container
or using the same service name for every worker.

## Verification

Start the base stack alone and then with the overlay.
Disable the collector and compare application readiness and request
latency.
