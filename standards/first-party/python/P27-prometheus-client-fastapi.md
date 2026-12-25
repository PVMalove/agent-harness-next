---
id: P27
title: Python — FastAPI Metrics with prometheus_client
audience:
  - developer
  - code-review
languages:
  - python
technologies: [prometheus]
tier: production
maturity: example
evidence:
  - repo: agent-harness-next
    path: standards/first-party/python/references/P27.py.txt
    kind: code
implements:
  - A33
related:
  - C09
---
# Python — FastAPI Metrics with prometheus_client

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A33 · Metrics and Cardinality](../architecture/A33-metrics-and-cardinality.md)
- [P13 · JSON Logging with Context Variables](P13-logging-json-contextvars.md)
- [OB04 · Latency Histograms and Fleet Percentiles](../architecture/observability/OB04-latency-histograms-and-fleet-percentiles.md)
- [C09 · Observability Checklist](../common/C09-observability-checklist.md)

A FastAPI app publishes Prometheus RED signals.

## Implementation Rules

1. Use one CollectorRegistry per process or test fixture.
2. Register an instrumentator or explicit collectors once.
3. Resolve the route template after dispatch.
4. Collapse unknown paths and normalize method and status labels.
5. Increment the in-flight gauge before work and decrement in
   finally.

## Good Example

A user ID embedded in a concrete URL must never become a label.
Group all requests for the order route under its template.
Keep namespace and subsystem stable so alert queries resolve after
deployment.

[View Python example for P27](references/P27.py.txt)

### Unbounded dimensions

#### Arrange

Send a fixed set of route and outcome combinations with many
distinct resource IDs.
Capture series counts before and after.

#### Exercise the boundary

Compare the route template to the raw request path in exported
attributes.
Check exception reasons for embedded free text.

#### Inspect the outcome

Series growth should follow the route and outcome combinations.
Move individual resource identifiers to logs or sampled spans.

### A33 · Metrics and Cardinality

Track pool checkout pressure, SQL failures, active requests and
message age alongside request duration.
Estimate series count as the product of label cardinalities and
histogram buckets.

Record the series count before and after random path parameters and
unmatched URLs.
Inspect failure and cancellation paths for gauges that never
decrement.

### Review against A33

Define a finite label vocabulary before registering a metric.
Use method, route template, status class and service.
Keep trace IDs, customer IDs, SQL text and raw paths out of labels.

Coarse dimensions limit drill-down but keep series counts
predictable.

### Regression check

Request two order IDs and many unknown paths.
Confirm one order series per status and one unmatched series.

## Anti-Pattern

Registering one counter per endpoint invocation or using raw URLs as
labels.

## Verification

Request many distinct resource IDs and unrecognized paths.
Compare series counts before and after.
Trigger a canceled response and verify in-flight work returns to
zero.
