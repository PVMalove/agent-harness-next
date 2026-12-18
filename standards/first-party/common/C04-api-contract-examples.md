---
id: C04
title: API Contract Examples
audience: [architect, developer, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
implements: [A07, A66]
---
# API Contract Examples

## Scope

A client consumes a paged endpoint.

## Implementation Rules

1. Publish examples for a page, end of results and invalid input.
2. Document nullable fields and continuation semantics.

## Good Example

GET /orders returns 200 with the last page. A null cursor ends the traversal. An invalid limit returns 422 with `{"error":{"code":"invalid_limit"}}`.

```json
{"data":[{"id":"o7"}],"meta":{"next":null}}
```

## Anti-Pattern

An empty page changes data from an array to an object and returns an undocumented 404.

## Verification

Validate each example against its response schema. Follow the cursor to the last page without repeating IDs.
