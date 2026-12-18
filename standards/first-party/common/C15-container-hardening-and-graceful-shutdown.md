---
id: C15
title: Container Hardening and Graceful Shutdown
audience: [architect, developer, code-review]
languages: [any]
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
implements: [A26, A60]
---
# Container Hardening and Graceful Shutdown

## Scope

A container receives traffic or owns a leased job.

## Implementation Rules

1. Run without root, drop capabilities and mount explicit writable paths.
2. Stop admission before draining and releasing resources.

## Good Example

Set runAsNonRoot and readOnlyRootFilesystem. Drop ALL capabilities. Within a 30-second grace period, allow 5 seconds for routing, 20 for work and 5 for cleanup.

```yaml
securityContext:
  runAsNonRoot: true
  readOnlyRootFilesystem: true
  allowPrivilegeEscalation: false
  capabilities: {drop: ["ALL"]}
```

## Anti-Pattern

Starting another batch after SIGTERM or relying on a writable root filesystem.

## Verification

Terminate under load with a read-only root. Confirm clean exit or safe redelivery and no lost acknowledgement.
