---
id: A34
title: Health and Readiness
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related:
  - A49
---
# Health and Readiness

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A49 · Availability and Recovery](A49-availability-and-recovery.md)

A scheduler decides whether to route traffic or restart a process.

- [KO01 · Kubernetes Probe Configuration](devops/kubernetes/KO01-kubernetes-probe-configuration.md)

## Normative Rules

1. Define which failure needs a restart, which failure should remove
   traffic and which dependency is optional.
2. Set a per-probe time limit below the scheduler timeout.

## Boundary Constraints

Liveness checks process progress.
Readiness checks the required store and broker for that role.
A migrator succeeds by exiting after a validated upgrade.
A disabled optional cache is not a liveness failure.

## Example

```yaml
livenessProbe:
  httpGet: {path: /live, port: 8080}
readinessProbe:
  httpGet: {path: /ready, port: 8080}
  timeoutSeconds: 2
```

### Database restart

#### Arrange

Observe the running service with a healthy connection pool.
Record live and ready responses independently.

#### Exercise the boundary

Restart the database and poll both routes through connection recovery.
Watch endpoint membership and process restart counts.

#### Inspect the outcome

A dependent role stops receiving traffic and rejoins after recovery.
A recoverable outage must not trigger a loop of process restarts.

### S28 · C# — ASP.NET Core Health Checks

Register checks with role-specific tags.
Select checks with endpoint predicates.
Bound dependency probes and restrict diagnostic detail in public
responses.

### P30 · Python — Health Endpoints FastAPI

Mount /health/live and /health/ready in the HTTP host.
Keep liveness local.
Probe only required adapters for this host through the configured
providers.
Bound probe durations and return a safe 503 if any mandatory resource is
unavailable.

### A49 · Availability and Recovery

At 99.9% over thirty days a time-based SLO allows 43.2 minutes of
unavailability.
Include detection, promotion, routing and validation in recovery time.
A replica can copy a mistaken deletion immediately.

Restore a backup at a recorded position, replay to the recovery point,
route a test request and compare both recovery time and missing events
with objectives.

## Trade-offs

Deep checks detect failures but can overload a struggling dependency.

## Verification Signals

Disconnect the database and watch readiness, restart count and incoming
traffic.
Restore the connection and confirm the process returns without manual
restart.

## Anti-Patterns

Using one dependency probe for both decisions.
