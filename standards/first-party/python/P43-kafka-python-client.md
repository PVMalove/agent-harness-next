---
id: P43
title: Python — Kafka Consumers and Offsets
audience: [developer, code-review]
languages: [python]
technologies: [kafka]
tier: highload
maturity: theory-only
evidence: []
implements: [A59, A10]
related: [C06]
---
# Python — Kafka Consumers and Offsets

## Scope

A Python consumer processes a Kafka partition.

This design has no verified implementation in the reference set. Test it before adoption.

## Implementation Rules

1. Key produced records by aggregate ID.
2. Disable automatic offset commits.
3. Process sequentially per partition and record inbox keys in the local transaction.

## Good Example

[View Python example for P43](references/P43.py.txt)

## Anti-Pattern

Committing the end of a fetched batch when an earlier record still runs.

## Verification

Revoke the partition after database commit. Replay with another consumer and verify a single effect and no offset gap.
