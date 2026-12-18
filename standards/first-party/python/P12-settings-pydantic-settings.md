---
id: P12
title: Python — Configuration with Pydantic Settings
audience: [developer, code-review]
languages: [python]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P12.py.txt
    kind: code
implements: [A14, A24]
related: [C06]
---
# Python — Configuration with Pydantic Settings

## Scope

A service loads settings and database credentials.

## Implementation Rules

1. Use BaseSettings with a service prefix and protected secret files.
2. Keep passwords in SecretStr and build a URL at connection time without interpolation.

## Good Example

[View Python example for P12](references/P12.py.txt)

## Anti-Pattern

Logging a model dump after manually unwrapping SecretStr.

## Verification

Use a fake password containing @ and a slash. Verify URL round-trip and absence of the value from logs and repr.
