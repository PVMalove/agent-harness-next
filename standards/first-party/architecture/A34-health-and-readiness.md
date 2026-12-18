---
id: A34
title: Health and Readiness
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A49]
---
# Health and Readiness

## Scope

A scheduler decides whether to route traffic or restart a process.

## Normative Rules

1. Test local progress for liveness.
2. Check required dependencies with short deadlines for readiness.

## Boundary Constraints

Exclude optional caches from mandatory checks when a bounded fallback exists. Keep probe details private.

## Example

```yaml
livenessProbe:
  httpGet: {path: /live, port: 8080}
readinessProbe:
  httpGet: {path: /ready, port: 8080}
  timeoutSeconds: 2
```

## Trade-offs

Deep checks detect failures but can overload a struggling dependency.

## Verification Signals

Take the required database offline. Traffic must drain without a restart loop.

## Anti-Patterns

Using one dependency probe for both decisions.
