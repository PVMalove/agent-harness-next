---
id: C10
title: Observability Smoke Recipe
audience: [architect, developer, code-review]
languages: [any]
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
implements: [A16, A36]
---
# Observability Smoke Recipe

## Scope

A release changes observability configuration.

## Implementation Rules

1. Send one known request.
2. Locate its JSON log, open the matching trace and compare the route counter before and after a scrape.

## Good Example

Call GET /orders/42 with a test request ID. Use the log trace_id to find the server and database spans. Look for the /orders/{id} series.

```sh
curl -fsS -H 'X-Request-ID: smoke-42' http://localhost:8080/orders/42
curl -fsS http://localhost:8080/metrics | grep http_requests_total
```

## Anti-Pattern

Searching metrics for a per-request identifier or accepting a dashboard with cached values.

## Verification

Repeat with a controlled rejection. Verify status changes and inspect collector targets if the span or counter is missing.
