---
id: A57
title: Read Replicas
audience: [architect, code-review]
languages: [any]
technologies: []
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A57.py.txt
    kind: code
related: [A47]
---
# Read Replicas

## Scope

Read replicas serve queries that tolerate delay.

## Normative Rules

1. Route only eligible reads to healthy replicas.
2. Check replay lag against the query budget and cap primary fallback.

## Boundary Constraints

Read before write and strict read-after-write flows must use authoritative state unless a replica proves the required position.

## Example

[View Python example for A57](references/A57.py.txt)

## Trade-offs

Followers increase read capacity but add lag and failover decisions.

## Verification Signals

Freeze replication and issue both a browse and a reservation. Verify bounded fallback and authoritative reservation data.

## Anti-Patterns

Making an authorization decision from an arbitrary follower.
