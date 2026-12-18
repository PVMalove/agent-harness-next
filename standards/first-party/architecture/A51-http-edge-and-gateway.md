---
id: A51
title: HTTP Edge and Gateway
audience: [architect, code-review]
languages: [any]
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A14]
---
# HTTP Edge and Gateway

## Scope

An ingress proxy fronts multiple services.

## Normative Rules

1. Route by explicit host and path.
2. Apply separate login, read and write budgets and return 429 with a retry interval on quota exhaustion.

## Boundary Constraints

Strip client identity headers and rebuild forwarding metadata only from trusted hops. Keep resource authorization in services.

## Example

```nginx
location /orders/ {
    proxy_set_header X-Actor-Id "";
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_pass http://orders;
}
```

## Trade-offs

Central limits protect capacity but can unfairly group clients behind one address.

## Verification Signals

Send forged forwarding headers and saturate login traffic. Verify independent read capacity and correct client identity.

## Anti-Patterns

Treating an internal route prefix as authentication.
