---
id: P23
title: Python — S3 Object Storage
audience:
  - developer
  - code-review
languages:
  - python
technologies:
  - s3
tier: core
maturity: example
evidence:
  - repo: agent-harness-next
    path: standards/first-party/python/references/P23.py.txt
    kind: code
implements:
  - A25
  - A29
related:
  - C06
---
# Python — S3 Object Storage

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A25 · Object Storage](../architecture/A25-object-storage.md)
- [A29 · External Integrations](../architecture/A29-external-integrations.md)
- [P22 · Telegram Updates with aiogram](P22-telegram-aiogram.md)
- [OBJ01 · S3 Multipart Upload Recovery](../architecture/technologies/s3/OBJ01-multipart-upload-recovery.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

A Python adapter uploads large files to S3-compatible storage.

## Implementation Rules

1. Expose put, get and delete through a service port.
2. Keep the bucket private and derive an opaque key from trusted
   tenant and object IDs.
3. Check size and type before publication and use bounded
   streaming.
4. Manage the async S3 client through a resource provider or
   isolate a blocking SDK behind a bounded adapter.

## Good Example

Cancellation of asyncio.to_thread does not stop the underlying upload.
Keep the stream alive and the permit held until the SDK completes.
Configure SDK timeouts and reconcile interrupted uploads by key.

An accepted upload can leave bytes behind if the metadata
transaction fails.
Store a pending reference or schedule orphan cleanup.
Return the stable key rather than signing a permanent public URL.

[View Python example for P23](references/P23.py.txt)

### Interrupted upload

#### Arrange

Allocate a private object key and record the intended owner before
accepting bytes.
Keep downloads disabled.

#### Exercise the boundary

Complete the upload and interrupt the metadata write.
Retry with the same operation identity while cleanup is pending.

#### Inspect the outcome

Compare object version and metadata before deleting an orphan.
A committed object must remain retrievable only by its authorized
owner.

### A25 · Object Storage

Upload to a private key and publish the reference only after
validating content.
On metadata failure retain an orphan cleanup path.
Check ownership again when issuing download access.

Simulate a storage success followed by database rollback.
Confirm the caller cannot retrieve the orphan and scheduled
cleanup cannot remove an active object.

### A29 · External Integrations

For a long speech job claim work, commit the lease, call the model
outside the transaction and accept the result only for the current
owner.
Reconcile ambiguous provider effects by stable operation ID.

Inject a lost response after acceptance and crash before recording
the result.
Confirm recovery uses the existing operation instead of producing
a second external effect.

## Anti-Pattern

Reading an unbounded upload fully into memory in an async
endpoint.

## Verification

Test with a disposable MinIO bucket.
Interrupt the stream, request another tenant's object and repeat
cleanup.
Verify no active reference points to incomplete data and resident
memory stays bounded.
