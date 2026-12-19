---
id: HM01
title: Helm Values Precedence and Rendering
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [helm]
tier: production
maturity: theory-only
evidence: []
related: [AR01, DO03]
---
# Helm Values Precedence and Rendering

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Trace a rendered Kubernetes field back to its
effective Helm input.

### Related mechanisms

- [AR01 · Argo CD Sync Waves and Health Gates](../argocd/AR01-sync-waves-and-health-gates.md)
- [DO03 · Kubernetes Rolling Capacity and Rollback](../DO03-kubernetes-rolling-capacity-and-rollback.md)

## Normative Rules

- Pin the chart revision and dependency
  versions.
- Preserve values file order.
- Use typed overrides deliberately and
  inspect rendered resources before rollout.

## Boundary Constraints

Chart defaults, parent values, user files and
command-line overrides can contribute
different values.

Local rendering cannot reproduce every
admission mutation.

## Example

```sh
helm template shop ./chart -f base.yaml -f prod.yaml \
  --set replicaCount=4 --show-only templates/deployment.yaml
```

Set replicaCount to two in base and three in
production.

Use a fixture chart that renders the field
directly.

Compare the manifest with and without the
final override.

### Decision table

| Observation | Action |
| --- | --- |
| Local manifest has the wrong value | Inspect ordered inputs |
| Live object differs from render | Check defaults and admission changes |

### Operational response

Inspect conditional templates and merged
maps.

Remove unexpected overrides at their owner.

Avoid saving rendered Secret contents in
build logs.

## Trade-offs

Layered files reduce duplication but hide
effective values when multiple owners
override the same key.

## Verification Signals

Reverse file order in a fixture and inspect
the replica count.

Compare selectors and image references with
the approved deployment.

### Technical reference

[Helm Values Precedence and Rendering — helm.sh](https://helm.sh/docs/chart_template_guide/values_files/)

## Anti-Patterns

Reviewing only the final values file without
rendering the chart.
