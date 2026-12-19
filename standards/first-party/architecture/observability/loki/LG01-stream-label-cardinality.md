---
id: LG01
title: Loki Stream Label Cardinality
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [lgtm, loki]
tier: production
maturity: theory-only
evidence: []
related: [A36, MT03]
---
# Loki Stream Label Cardinality

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Choose Loki stream labels for
application logs with frequent request
and pod identifiers.

### Related mechanisms

- [A36 · Local Observability Stack](../../A36-local-observability-stack.md)
- [MT03 · Prometheus Label Cardinality Control](../prometheus/MT03-label-cardinality-control.md)

## Normative Rules

- Index stable dimensions such as
  service and environment.
- Keep high-cardinality fields in
  structured metadata where supported or
  parse them at query time.

## Boundary Constraints

A unique label set defines a stream.

Short-lived labels fragment chunks even
at unchanged log volume.

Query-time extraction still consumes
CPU.

## Example

```text
{service="checkout", environment="test"}
  | json | level="error"
```

Send one thousand distinct request IDs
through two services.

Compare a stream per request with a
fixed service selector and a JSON
payload carrying request_id.

### Decision table

| Observation | Action |
| --- | --- |
| Stable service dimension | Use an indexed label |
| Unique request attribute | Keep structured metadata or parse the payload |

### Operational response

Inspect stream creation rate and chunk
utilization.

Remove unbounded labels at the collector
and coordinate dashboard changes before
deployment.

## Trade-offs

Fewer streams improve chunk use but
broad queries may scan more log data.

Start with a selective stable label.

## Verification Signals

Confirm a known error can still be found
by request ID.

Compare ingestion rejection counts and
active streams.

### Technical reference

[Loki Stream Label Cardinality — grafana.com](https://grafana.com/docs/loki/latest/get-started/labels/cardinality/)

## Anti-Patterns

Promoting every parsed JSON attribute to
an indexed label.
