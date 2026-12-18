---
id: C06
title: Standards Review Checklist
audience: [architect, developer, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
implements: [A03, A17]
related: [C09]
---
# Standards Review Checklist

## Scope

A reviewer evaluates a change against supplied and local standards.

## Implementation Rules

1. Resolve applicable IDs from the index by audience, language and tier.
2. Read the effective local rules and linked exceptions.
3. Flag theory-only guidance as unverified.

## Good Example

For a direct broker send before commit, cite A10, the changed handler and a rollback scenario. Request a test proving that a failed transaction sends nothing.

```yaml
rule: A10
location: orders/cancel/handler
trigger: database rollback after publish
impact: false cancellation notice
check: rollback must leave the relay empty
```

## Anti-Pattern

Blocking a change on personal preference without a rule, causal failure or location.

## Verification

For each finding, reproduce the trigger and trace it to the effective rule. Check C09 for changed runtime signals and distinguish missing evidence from a violation.
