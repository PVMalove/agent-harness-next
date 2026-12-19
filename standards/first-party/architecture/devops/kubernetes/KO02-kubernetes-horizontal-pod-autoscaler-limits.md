---
id: KO02
title: Kubernetes Horizontal Pod Autoscaler Limits
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [kubernetes]
tier: production
maturity: theory-only
evidence: []
related: [DO03, KO01, A72]
---
# Kubernetes Horizontal Pod Autoscaler Limits

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Scale a stateless workload using a metric that reflects its limiting
resource.
Choose minimum capacity from startup delay and maximum capacity from the
shared resources available during rollout.

### Related mechanisms

- [DO03 · Kubernetes Rolling Capacity and Rollback](../DO03-kubernetes-rolling-capacity-and-rollback.md)
- [KO01 · Kubernetes Probe Configuration](KO01-kubernetes-probe-configuration.md)
- [A72 · Capacity Estimation and Sizing](../../A72-capacity-estimation-and-sizing.md)

## Normative Rules

- Set resource requests for utilization-based metrics.
- Verify the metrics API returns samples for the intended pods.
- Set minimum and maximum replicas.
- Define stabilization and rate policies to prevent oscillation after
  short load changes.

## Boundary Constraints

The utilization target relates usage to resource requests.
Missing requests or missing samples can prevent the expected decision.
The controller considers readiness and tolerance.
A scale recommendation does not guarantee that nodes can schedule the new
pods.

## Example

```yaml
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata: {name: reader}
spec:
  scaleTargetRef: {apiVersion: apps/v1, kind: Deployment, name: reader}
  minReplicas: 3
  maxReplicas: 12
  metrics:
    - type: Resource
      resource:
        name: cpu
        target: {type: Utilization, averageUtilization: 60}
  behavior:
    scaleDown: {stabilizationWindowSeconds: 300}
```

With six ready pods averaging ninety percent utilization, the simple
ratio gives nine desired replicas before controller adjustments.
At twelve replicas and ten database slots each, reserve 120 slots plus
rollout and draining overhead.

### Diagnostics

Inspect current metrics, desired replicas, scaling conditions and pending
pods.
Compare queue age and completed requests after a scale event.
High latency with low CPU can indicate a dependency bottleneck that CPU
scaling cannot relieve.

### Operational response

If additional replicas overload a shared store, cap scale-out and enforce
admission limits.
Coordinate ownership of the replica field with the deployment reconciler.
Restore the tested capacity policy after an incident.

## Trade-offs

A larger floor absorbs bursts but costs resources.
A longer scale-down window limits churn while retaining idle pods.

## Verification Signals

- Measure time from burst to usable capacity.
- Test missing metrics, node scarcity and scale-down during active work.
- Confirm the shared pool remains within its budget.

### Reference

[Kubernetes Horizontal Pod Autoscaler Limits — technical documentation](https://kubernetes.io/docs/tasks/run-application/horizontal-pod-autoscale/)

## Anti-Patterns

- Scaling solely from CPU when workers wait on I/O.
- Setting the upper limit from node count without checking backend
  capacity.
