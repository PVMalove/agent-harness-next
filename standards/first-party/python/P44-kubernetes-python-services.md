---
id: P44
title: Python — Service Deployment on Kubernetes
audience: [developer, code-review]
languages: [python]
technologies: [kubernetes]
tier: production
maturity: theory-only
evidence: []
implements: [A60]
related: [C06]
---
# Python — Service Deployment on Kubernetes

## Scope

Kubernetes runs FastAPI hosts and asyncio workers.

This design has no verified implementation in the reference set. Test it before adoption.

## Implementation Rules

1. Set independent probes, requests and limits.
2. Bound HPA replicas by database capacity.
3. Load credentials from Secrets and stop worker intake on SIGTERM.

## Good Example

[View Python example for P44](references/P44.py.txt)

## Anti-Pattern

Making liveness depend on broker availability or giving a worker longer to drain than the pod grace period.

## Verification

Send SIGTERM to a busy Linux pod. Check readiness falls before termination and unfinished work becomes available for redelivery.
