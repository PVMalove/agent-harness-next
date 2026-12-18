---
id: A65
title: Polyglot Persistence and NoSQL Search
audience: [architect, code-review]
languages: [any]
technologies: []
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A46]
---
# Polyglot Persistence and NoSQL Search

## Scope

A service adds document and search stores for specialized reads.

## Normative Rules

1. Name the authoritative store.
2. Project by revision into MongoDB or OpenSearch and publish a freshness watermark.

## Boundary Constraints

Build a new search index before switching its alias. Return 503 if required freshness cannot be established.

## Example

```json
{"actions":[{"remove":{"index":"products_7","alias":"live"}},{"add":{"index":"products_8","alias":"live"}}]}
```

## Trade-offs

Specialized stores improve query shape but require independent recovery and drift checks.

## Verification Signals

Replay older revisions during a reindex. Verify stable results before and after the alias switch.

## Anti-Patterns

Writing three stores from one handler and assuming atomic success.
