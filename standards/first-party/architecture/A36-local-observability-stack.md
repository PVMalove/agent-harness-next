---
id: A36
title: Local Observability Stack
audience: [architect, code-review]
languages: [any]
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A16]
---
# Local Observability Stack

## Scope

Developers need local traces, metrics and logs.

## Normative Rules

1. Provide an optional overlay with Prometheus, Loki, Tempo and Grafana.
2. Expose only Grafana to the host by default.

## Boundary Constraints

Use a derived field to link a log trace ID to Tempo. Isolate object storage prefixes and credentials.

## Example

```sh
docker compose -f compose.yaml -f monitoring.yaml up -d
curl -fsS -H 'X-Request-ID: smoke-7' http://localhost:8080/orders
```

## Trade-offs

An integrated stack reproduces correlation problems but increases local memory use.

## Verification Signals

Start without the overlay, then enable it and follow a log entry to its trace and request metric.

## Anti-Patterns

Indexing trace IDs as Loki labels.
