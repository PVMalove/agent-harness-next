---
id: A41
title: API Versioning
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A07]
---
# API Versioning

## Scope

A public HTTP representation changes while old clients remain active.

## Normative Rules

1. Select a version scheme and publish the supported interval.
2. Version removals, incompatible types and new mandatory input.

## Boundary Constraints

Keep compatibility mapping at the edge. Announce deprecation and measure remaining consumers before removal.

## Example

```http
HTTP/1.1 200 OK
Sunset: Thu, 31 Dec 2026 23:59:59 GMT
Link: </v2/orders>; rel="successor-version"
```

## Trade-offs

Parallel versions increase maintenance but allow independent client upgrades.

## Verification Signals

Run the last supported client against the new server. Compare field types, defaults and error semantics.

## Anti-Patterns

Changing a price from cents to decimal units under the same field name.
