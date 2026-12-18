---
id: C15
title: Container Hardening and Graceful Shutdown
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
implements:
  - A26
  - A60
---
# Container Hardening and Graceful Shutdown

## Scope

[N01 · System Design Reading Map](../architecture/navigation/N01-reading-map.md)

- [A26 · Containerization and Runtime](../architecture/A26-containerization-and-runtime.md)
- [A60 · Container Orchestration with Kubernetes](../architecture/A60-container-orchestration-kubernetes.md)

A workload has a termination deadline and handles live requests or
leased work.

## Implementation Rules

1. Drop unused capabilities and run the production container as a
   non-root user.
2. Mount explicit writable locations.
3. On termination stop intake, remove readiness, drain bounded work,
   flush completed outcomes and release resources.
4. Count preStop time in the grace period.

## Good Example

Set runAsNonRoot and readOnlyRootFilesystem.
Drop ALL capabilities.
Within a 30-second grace period, allow 5 seconds for routing, 20 for
work and 5 for cleanup.

```yaml
securityContext:
  runAsNonRoot: true
  readOnlyRootFilesystem: true
  allowPrivilegeEscalation: false
  capabilities: {drop: ["ALL"]}
```

### Restart with an empty filesystem

#### Arrange

Start a fresh container using the published image and role
configuration.
Complete one operation and retain its ID.

#### Exercise the boundary

Replace the container without copying its writable layer.
Reconnect to the durable stores and query that operation.

#### Inspect the outcome

Check that acknowledged state survives replacement and transient files
can be regenerated without rerunning business commands.

### A26 · Containerization and Runtime

For each host compare Docker target, Compose service, chart workload and
CI build job.
Use a one-shot migration role.
A process that starts an empty polling loop is not evidence that the
business worker runs.

Run a real job through each worker image.
Check the release values replace mutable image tags and a non-web worker
starts without the web runtime.

### A60 · Container Orchestration with Kubernetes

Plan HPA maximum replicas against pool capacity.
Set resource requests, placement constraints, disruption budgets and
default-deny network policies with required egress.
Include preStop time in the termination budget.

Render production values and compare workloads with image targets.
Drain a node during rollout, stop a worker mid-job and check a missing
egress rule fails observably.

## Anti-Pattern

Starting another batch after SIGTERM or relying on a writable root
filesystem.

## Verification

Send SIGTERM during delivery.
Compare time to exit with the configured grace period and count
reprocessed events.
Verify a read-only root and no access to another host's secrets.
