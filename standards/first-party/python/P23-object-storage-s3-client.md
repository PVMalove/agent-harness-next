---
id: P23
title: Python — S3 Object Storage
audience: [developer, code-review]
languages: [python]
technologies: [s3]
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P23.py.txt
    kind: code
implements: [A25, A29]
related: [C06]
---
# Python — S3 Object Storage

## Scope

A Python adapter uploads large files to S3-compatible storage.

## Implementation Rules

1. Generate a scoped opaque key from trusted IDs.
2. Stream the validated input through a port and bound blocking SDK work.
3. Persist a key instead of an expiring URL.

## Good Example

[View Python example for P23](references/P23.py.txt)

## Anti-Pattern

Reading an unbounded upload fully into memory in an async endpoint.

## Verification

Use MinIO to upload a multi-part fixture. Cancel a transfer and check cleanup, memory use and tenant isolation.
