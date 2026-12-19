---
id: T10
title: Envoy Upstream Circuit Breaking and Pool Limits
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: [envoy]
tier: highload
maturity: theory-only
evidence: []
related:
  - A55
---
# Envoy Upstream Circuit Breaking and Pool Limits

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [A55 · Bulkhead Isolation](../A55-bulkhead-isolation.md)
- [T08 · gRPC Request Hedging and Attempt Budgets](T08-grpc-request-hedging-and-attempt-budgets.md)
- [EV01 · Envoy Outlier Detection](envoy/EV01-outlier-detection.md)
- [SD01 · Admission Control and Tenant Fairness](../system-design/SD01-admission-control-and-tenant-fairness.md)

Use per-cluster resource limits in a proxy to reject excess
work before upstream connections and pending requests
consume all proxy capacity.
Size them with application concurrency and replica count.

## Normative Rules

- The operator must define explicit limits for connections,
  pending requests, active requests and retries.
- Select the intended routing priority and upstream
  cluster.
- Ensure application and proxy timeouts leave room to
  propagate a refusal.
- Measure the aggregate effect across all proxies.

## Boundary Constraints

The limits apply to proxy-managed resources.
They do not provide a global database quota or a
failure-rate state machine.
Multiplexing permits several active requests per
connection.
Connection limits alone cannot bound concurrent HTTP/2
streams.

## Example

```yaml
circuit_breakers:
  thresholds:
    - priority: DEFAULT
      max_connections: 32
      max_pending_requests: 16
      max_requests: 64
      max_retries: 4
```

Place this fragment on the upstream cluster and validate
the rendered configuration against the deployed binary.
The numbers illustrate a single proxy.
Ten equal proxies can admit roughly 640 active requests
before other constraints.
Account for overlap during rolling updates.

### Implementation details

Hold responses open on a controlled upstream.
Exhaust active requests while keeping connections
available.
Then restrict connection establishment to exercise the
pending queue.
Observe the corresponding overflow counters and response
flags independently.

### Recovery procedure

Stop retries on local saturation.
Reduce offered concurrency before lifting limits.
Drain pending work and verify that successful traffic
returns without a synchronized retry wave.
Inspect the effective cluster configuration after rollout.

## Trade-offs

Short queues reject bursts early.
Larger queues can absorb brief variation while increasing
waiting time.
A separate high-priority pool can protect essential traffic
only when the backend also reserves resources for it.

## Verification Signals

- Compare upstream active requests, pending overflow,
  connection overflow, retry overflow and application
  admission counts.
- Exercise both HTTP/1.1 and HTTP/2 where supported.
- Check behavior when scaling the number of proxies.

### Technical reference

[Envoy Upstream Circuit Breaking and Pool Limits — source documentation](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/circuit_breaking)

## Anti-Patterns

- Copying a global capacity number into every sidecar.
- Treating a local circuit-breaker overflow as proof that
  the upstream returned an application error.
