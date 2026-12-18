---
id: P24
title: Python — Speech Recognition with Whisper
audience:
  - developer
  - code-review
languages:
  - python
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P24.py.txt
    kind: code
implements:
  - A29
related:
  - C06
---
# Python — Speech Recognition with Whisper

## Scope

A worker invokes Whisper for audio transcription.

## Implementation Rules

1. Claim a durable transcription job and commit before decoding.
2. Check the media container and size.
3. Keep model binaries and dependencies in a dedicated process or
   optional extra.
4. Bound decode time, concurrency, temporary disk and model execution.
5. Save the result only if the lease still belongs to this attempt.

## Good Example

A worker fetches audio by private object key, decodes in an isolated
directory and cleans temporary files on exit.
Invalid audio is a terminal input rejection.
Provider unavailability can enter the bounded retry policy.

[View Python example for P24](references/P24.py.txt)

### Ambiguous provider timeout

#### Arrange

Send a request with a stable operation key and arrange for the provider
to accept it before the connection drops.

#### Exercise the boundary

Read the remote receipt or status by the same key.
If lookup is unavailable, keep the operation explicitly unresolved.

#### Inspect the outcome

Reconcile before resubmission.
Compare provider receipts and local completion records to exclude a
second external effect.

### A29 · External Integrations

For a long speech job claim work, commit the lease, call the model
outside the transaction and accept the result only for the current
owner.
Reconcile ambiguous provider effects by stable operation ID.

Inject a lost response after acceptance and crash before recording the
result.
Confirm recovery uses the existing operation instead of producing a
second external effect.

### Review against A29

Define a port for each provider capability and a bounded request
lifetime.
Distinguish permanent rejection, throttling, temporary outage and
unknown completion.

An adapter costs mapping code but lets the application treat provider
outages consistently.

### Regression check

Start the API without the model extra.
Expire the worker lease during inference and verify a late result cannot
replace a new owner’s result.

## Anti-Pattern

Holding a database transaction open while loading model weights or
running inference.

## Verification

Start the API without the model package.
Feed malformed audio and force a timeout.
Expire a lease mid-inference and confirm the late result cannot
overwrite the replacement worker's transcription.
