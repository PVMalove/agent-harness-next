---
id: A12
title: Messaging and Workflow
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A63]
---
# Messaging and Workflow

## Scope

Work crosses a process or service boundary.

## Normative Rules

1. Address commands to one owner.
2. Publish past-tense facts for independent subscribers and correlate replies by workflow ID.

## Boundary Constraints

Use a local job queue for private tasks. Persist workflow state when a remote outcome controls the next step.

## Example

```json
{"type":"PaymentCaptured","id":"evt-7","workflow":"checkout-8","version":2}
```

## Trade-offs

Choreography limits coupling but makes long compensations hard to trace.

## Verification Signals

Deliver a payment reply twice and out of order. Verify a single legal transition.

## Anti-Patterns

Using subscriber execution order as a workflow engine.
