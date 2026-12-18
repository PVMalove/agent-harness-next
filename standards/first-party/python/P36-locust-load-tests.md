---
id: P36
title: Python — Locust Load Tests
audience: [developer, code-review]
languages: [python]
technologies: []
tier: highload
maturity: theory-only
evidence: []
implements: [A52]
related: [C06]
---
# Python — Locust Load Tests

## Scope

Locust exercises a Python service under a defined SLO.

This design has no verified implementation in the reference set. Test it before adoption.

## Implementation Rules

1. Model realistic task weights and think time.
2. Group dynamic URLs by route and make CI exit nonzero when error or latency limits fail.

## Good Example

[View Python example for P36](references/P36.py.txt)

## Anti-Pattern

Treating an empty run as a successful performance test.

## Verification

Run headless with fixed users, spawn rate and duration. Inject slow responses and verify CI fails even at zero transport errors.
