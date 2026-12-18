---
id: S28
title: C# — ASP.NET Core Health Checks
audience:
  - developer
  - code-review
languages:
  - csharp
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S28.cs.txt
    kind: code
implements:
  - A34
related:
  - C09
---
# C# — ASP.NET Core Health Checks

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A34 · Health and Readiness](../architecture/A34-health-and-readiness.md)
- [C09 · Observability Checklist](../common/C09-observability-checklist.md)
- [S13 · Structured Logging with Serilog](S13-logging-serilog.md)
- [S25 · OpenTelemetry .NET](S25-opentelemetry-dotnet.md)

ASP.NET Core distinguishes process health from traffic
admission.

- [KO01 · Kubernetes Probe Configuration](../architecture/devops/kubernetes/KO01-kubernetes-probe-configuration.md)

## Implementation Rules

1. Register checks with role-specific tags.
2. Select checks with endpoint predicates.
3. Bound dependency probes and restrict diagnostic detail in
   public responses.

## Good Example

An unavailable write database removes the API from ready
endpoints.
The process remains live while it can recover connections.
A read-only role may have different requirements.

[View C# example for S28](references/S28.cs.txt)

### Database restart

#### Arrange

Observe the running service with a healthy connection pool.
Record live and ready responses independently.

#### Exercise the boundary

Restart the database and poll both routes through connection
recovery.
Watch endpoint membership and process restart counts.

#### Inspect the outcome

A dependent role stops receiving traffic and rejoins after
recovery.
A recoverable outage must not trigger a loop of process
restarts.

### A34 · Health and Readiness

Liveness checks process progress.
Readiness checks the required store and broker for that
role.
A migrator succeeds by exiting after a validated upgrade.
A disabled optional cache is not a liveness failure.

Disconnect the database and watch readiness, restart count
and incoming traffic.
Restore the connection and confirm the process returns
without manual restart.

### Review against A34

Define which failure needs a restart, which failure should
remove traffic and which dependency is optional.
Set a per-probe time limit below the scheduler timeout.

Deep checks detect failures but can overload a struggling
dependency.

### Regression check

Disable the broker and confirm /ready returns 503 while
/live succeeds.
Restore it and verify automatic recovery.

## Anti-Pattern

Marking the pod dead whenever the message broker restarts.

## Verification

Stop and restore the database.
Observe HTTP status transitions on both routes and confirm
that probe traffic does not exhaust the connection pool.
