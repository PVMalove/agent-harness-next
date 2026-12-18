---
id: P41
title: Python — SQLAlchemy Read Replicas
audience: [developer, code-review]
languages: [python]
technologies: []
tier: highload
maturity: theory-only
evidence: []
implements: [A57]
related: [C06]
---
# Python — SQLAlchemy Read Replicas

## Scope

A SQLAlchemy service routes read traffic.

This design has no verified implementation in the reference set. Test it before adoption.

## Implementation Rules

1. Use separate async engines and session factories for primary and follower.
2. Route a whole operation once.
3. Require authoritative reads for writes and read-your-writes.

## Good Example

[View Python example for P41](references/P41.py.txt)

## Anti-Pattern

Switching engines midway through a transaction or routing by SQL text alone.

## Verification

Simulate missing lag metrics and an immediate read after commit. Check both select the primary and enforce its fallback concurrency cap.
