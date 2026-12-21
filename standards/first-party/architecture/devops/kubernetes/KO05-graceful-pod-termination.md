---
id: KO05
title: Kubernetes Graceful Pod Termination
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [kubernetes]
tier: production
maturity: theory-only
evidence: []
related: [DO03, KO01]
---
# Kubernetes Graceful Pod Termination

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Drain a Kubernetes pod without abandoning
accepted requests or leased work.

### Related mechanisms

- [DO03 · Kubernetes Rolling Capacity and Rollback](../DO03-kubernetes-rolling-capacity-and-rollback.md)
- [KO01 · Kubernetes Probe Configuration](KO01-kubernetes-probe-configuration.md)

## Normative Rules

- Stop new work when shutdown begins.
- Bound hook time and handler drain time.
- Keep durable receipts for work interrupted
  by forced termination.

## Boundary Constraints

Endpoint removal and local shutdown progress
independently.

The termination grace period includes preStop
execution.

Traffic may arrive over existing connections.

## Example

```yaml
terminationGracePeriodSeconds: 40
containers:
  - name: api
    image: example.invalid/api:v1
```

For a ten-second hook reserve twenty-five
seconds for drain and five for cleanup margin.

Replace the illustrative image and instrument
actual signal delivery.

### Decision table

| Observation | Action |
| --- | --- |
| Handler finishes within grace | Record the durable outcome |
| Process dies with an active claim | Recover after lease expiry |

### Operational response

Inspect endpoint readiness, open connections
and exit reason.

Reduce intake earlier when the drain exceeds
its budget.

Reclaim expired leases safely.

## Trade-offs

Long grace periods reduce interruption but
slow replacement and consume overlapping
capacity.

## Verification Signals

Delete a busy test pod.

Trace a request admitted before shutdown and a
late retry.

Verify each durable operation completes once.

### Technical reference

[Kubernetes Graceful Pod Termination — kubernetes.io](https://kubernetes.io/docs/concepts/workloads/pods/pod-lifecycle/)

## Anti-Patterns

Sleeping through the entire grace period
before handling termination.
