---
id: P24
title: Python — Speech Recognition with Whisper
audience: [developer, code-review]
languages: [python]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P24.py.txt
    kind: code
implements: [A29]
related: [C06]
---
# Python — Speech Recognition with Whisper

## Scope

A worker invokes Whisper for audio transcription.

## Implementation Rules

1. Isolate the model behind a transcription port and install it as an optional extra.
2. Claim a durable job before inference and store the result in a fresh transaction.

## Good Example

[View Python example for P24](references/P24.py.txt)

## Anti-Pattern

Holding a database transaction open while loading model weights or running inference.

## Verification

Start the API without the model extra. Expire the worker lease during inference and verify a late result cannot replace a new owner’s result.
