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

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A29 · External Integrations](../architecture/A29-external-integrations.md) · [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [P22 · Telegram Updates with aiogram](P22-telegram-aiogram.md) · [P23 · S3 Object Storage](P23-object-storage-s3-client.md)

A worker invokes Whisper for audio transcription.

## Implementation Rules

1. Claim a durable transcription job and commit before decoding.
2. Check the media container and size.
3. Keep model binaries and dependencies in a dedicated process or
   optional extra.
4. Bound decode time, concurrency, temporary disk and model execution.
5. Save the result only if the lease still belongs to this attempt.

## Good Example

Cancelling an await on a background thread cannot stop native inference.
Use an isolated process for a hard execution limit and release its
working directory only after the process has stopped.

A worker fetches audio by private object key, decodes in an isolated
directory and cleans temporary files on exit.
Invalid audio is a terminal input rejection.
Provider unavailability can enter the bounded retry policy.

[View Python example for P24](references/P24.py.txt)

### Lease expiry during transcription

#### Arrange

Create one transcription job for a private audio
object.
Use a temporary directory per attempt and replace the
model with a controllable async adapter.
Pause attempt A after decoding.

#### Exercise the boundary

Advance the lease clock until attempt B claims the same
job.
Let B write a transcript before releasing A.
Give the two attempts distinct transcript text to make
stale overwrites visible.

#### Inspect the outcome

The stored transcript belongs to B and the job is
complete.
The conditional write for A affects zero rows.
Both temporary directories disappear after cleanup.
Check that no audio bytes or transcript text reached
application logs.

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
