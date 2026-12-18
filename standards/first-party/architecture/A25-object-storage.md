---
id: A25
title: Object Storage
audience: [architect, code-review]
languages: [any]
technologies: [s3]
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A29]
---
# Object Storage

## Scope

A service accepts large user objects.

## Normative Rules

1. Stream content under an opaque key.
2. Store the owner, size, checksum and lifecycle state in the database.

## Boundary Constraints

Authorize downloads before issuing a short-lived link. Reconcile orphan objects after failed metadata commits.

## Example

```json
{"key":"tenant7/objects/93","size":8192,"state":"pending","owner":"tenant7"}
```

## Trade-offs

Independent storage scales capacity but removes atomicity across object and metadata writes.

## Verification Signals

Interrupt an upload before finalization. Confirm no download and eventual cleanup.

## Anti-Patterns

Using an untrusted filename as the storage key.
