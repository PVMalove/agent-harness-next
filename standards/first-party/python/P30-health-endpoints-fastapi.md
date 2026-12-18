---
id: P30
title: Python — Health Endpoints FastAPI
audience:
  - developer
  - code-review
languages:
  - python
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P30.py.txt
    kind: code
implements:
  - A34
related:
  - C09
---
# Python — Health Endpoints FastAPI

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A34 · Health and Readiness](../architecture/A34-health-and-readiness.md)
- [C09 · Observability Checklist](../common/C09-observability-checklist.md)
- [P13 · JSON Logging with Context Variables](P13-logging-json-contextvars.md)
- [P26 · OpenTelemetry](P26-opentelemetry-python.md)

A FastAPI host exposes probes.

- [KO01 · Kubernetes Probe Configuration](../architecture/devops/kubernetes/KO01-kubernetes-probe-configuration.md)

## Implementation Rules

1. Mount /health/live and /health/ready in the HTTP host.
2. Keep liveness local.
3. Probe only required adapters for this host through the configured
   providers.
4. Bound probe durations and return a safe 503 if any mandatory
   resource is unavailable.

## Good Example

For a service with a primary and a mandatory read store, run bounded
probes concurrently.
Do not fail the API because an optional enrichment cache is
unavailable.
Match the orchestrator path and timeout to the actual endpoint.

[View Python example for P30](references/P30.py.txt)

### Database restart

#### Arrange

Observe the running service with a healthy connection pool.
Record live and ready responses independently.

#### Exercise the boundary

Restart the database and poll both routes through connection
recovery.
Watch endpoint membership and process restart counts.

#### Inspect the outcome

A dependent role stops receiving traffic and rejoins after recovery.
A recoverable outage must not trigger a loop of process restarts.

### A34 · Health and Readiness

Liveness checks process progress.
Readiness checks the required store and broker for that role.
A migrator succeeds by exiting after a validated upgrade.
A disabled optional cache is not a liveness failure.

Disconnect the database and watch readiness, restart count and
incoming traffic.
Restore the connection and confirm the process returns without
manual restart.

### Review against A34

Define which failure needs a restart, which failure should remove
traffic and which dependency is optional.
Set a per-probe time limit below the scheduler timeout.

Deep checks detect failures but can overload a struggling
dependency.

### Regression check

Have adapters translate unavailable dependencies to ConnectionError.
Stall each dependency and check the container probe times out after
the app responds.

## Anti-Pattern

Starting expensive migrations as part of a health check.

## Verification

Stall one required database and check traffic removal without
restarts.
Restore it and observe readiness.
Disable a noncritical adapter and verify the documented fallback
remains available.
