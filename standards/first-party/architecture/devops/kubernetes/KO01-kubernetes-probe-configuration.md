---
id: KO01
title: Kubernetes Probe Configuration
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [kubernetes]
tier: production
maturity: theory-only
evidence: []
related: [DO03, A34, KO02]
---
# Kubernetes Probe Configuration

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Configure startup, readiness and liveness independently for a
long-running HTTP process.
Each endpoint must describe a condition for which the orchestrator
has an appropriate response.

### Related mechanisms

- [DO03 · Kubernetes Rolling Capacity and Rollback](../DO03-kubernetes-rolling-capacity-and-rollback.md)
- [A34 · Health and Readiness](../../A34-health-and-readiness.md)
- [KO02 · Kubernetes Horizontal Pod Autoscaler Limits](KO02-kubernetes-horizontal-pod-autoscaler-limits.md)

## Normative Rules

- Use startup to protect slow initialization.
- Use readiness to control admission to service endpoints.
- Reserve liveness failure for local conditions where restart helps.
- Bound each handler and keep it cheaper than the work it protects.

## Boundary Constraints

A successful startup probe enables the other probes.
Failed readiness changes traffic eligibility without restarting the
container.
Repeated liveness failures can cause a restart.
A dependency outage in a liveness check can therefore restart every
replica together.

## Example

```yaml
startupProbe:
  httpGet: {path: /health/live, port: 8080}
  periodSeconds: 5
  failureThreshold: 24
readinessProbe:
  httpGet: {path: /health/ready, port: 8080}
  timeoutSeconds: 2
livenessProbe:
  httpGet: {path: /health/live, port: 8080}
  periodSeconds: 10
```

Place the fragment on the container.
The startup configuration gives roughly two minutes for a local
endpoint that succeeds only after initialization.
Use a dedicated startup route if liveness becomes healthy earlier.
Confirm the ports match the actual listener.

### Diagnostics

Record container events, restart count, ready transitions and
EndpointSlice conditions.
Compare local endpoint duration with probe timeout.
Check CPU throttling and thread starvation before attributing a
failed response to deadlock.

### Operational response

If an external outage causes restarts, remove that dependency from
liveness.
Leave mandatory dependency checks on readiness with bounded timeouts.
Confirm at least one healthy replacement before rolling out a new
probe policy.

## Trade-offs

Frequent probes shorten detection but add traffic.
Aggressive thresholds amplify transient resource pressure.
Slow checks delay removal and can compete with foreground
connections.

## Verification Signals

- Start with a slow initialization, then interrupt a mandatory
  database and finally stall the local process.
- Verify startup protection, readiness withdrawal and a local restart
  as separate outcomes.

### Reference

[Kubernetes Probe Configuration — technical documentation](https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/)

## Anti-Patterns

- Using one deep endpoint for every probe.
- Returning sensitive diagnostics in an unauthenticated response.
