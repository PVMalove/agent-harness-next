---
id: A24
title: Configuration and Secrets
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A24.py.txt
    kind: code
related: [A14]
---
# Configuration and Secrets

## Scope

Hosts load configuration and credentials at startup or rotation.

## Normative Rules

1. Validate nonsecret settings before serving.
2. Resolve secrets from a protected source when opening the resource.

## Boundary Constraints

Exclude secret values from source control, object representations, logs and validation errors.

## Example

[View Python example for A24](references/A24.py.txt)

## Trade-offs

Late resolution enables rotation but needs an explicit client refresh policy.

## Verification Signals

Rotate a test credential and reconnect. Scan captured errors for the test value.

## Anti-Patterns

Printing the full environment to diagnose startup.
