---
id: C17
title: k6 Load Test Recipe
audience: [architect, developer, code-review]
languages: [any]
technologies: [k6]
tier: highload
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
implements: [A52, A48]
---
# k6 Load Test Recipe

## Scope

CI executes a Grafana k6 scenario.

## Implementation Rules

1. Model authenticated arrival rates, warm-up and data distribution.
2. Set thresholds for p95, p99, failures and dropped iterations before execution.

## Good Example

For an illustrative read SLO, set http_req_duration thresholds to p(95)<250 and p(99)<500 in milliseconds. Refresh test JWTs and report quota rejections separately.

```javascript
import http from "k6/http"
export const options = {
  vus: 5, duration: "1m",
  thresholds: {http_req_duration: ["p(95)<250", "p(99)<500"],
               http_req_failed: ["rate<0.01"]}
}
export default function () {
  http.get(__ENV.BASE_URL + "/orders", {
    headers: {Authorization: "Bearer " + __ENV.TEST_TOKEN}
  })
}
```

## Anti-Pattern

Counting every 429 as a successful fast read or reporting only aggregate throughput.

## Verification

Force a latency breach. Verify a nonzero k6 exit and retain scenario, revision, arrival rate and percentile summary without credentials.
