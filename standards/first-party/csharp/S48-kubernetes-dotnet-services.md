---
id: S48
title: C# — Kubernetes Deployment
audience: [developer, code-review]
languages: [csharp]
technologies: [kubernetes, helm, argocd]
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S48.cs.txt
    kind: code
implements: [A60]
related: [C06]
---
# C# — Kubernetes Deployment

## Scope

A .NET host runs under Helm and Argo CD.

## Implementation Rules

1. Render probes, resource requests, HPA bounds, PDB and network policy per host.
2. Budget preStop and host shutdown within the pod grace period.
3. Check runtime memory limits before tuning GC.

## Good Example

[View C# example for S48](references/S48.cs.txt)

## Anti-Pattern

Setting a 30-second host timeout inside a 30-second pod grace period that already spends 10 seconds in preStop.

## Verification

Render the chart and drain a busy pod. Check readiness, completed batches and cgroup peak memory during replacement.
