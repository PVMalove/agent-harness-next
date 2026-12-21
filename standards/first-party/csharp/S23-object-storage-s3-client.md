---
id: S23
title: C# — S3 Object Storage
audience:
  - developer
  - code-review
languages:
  - csharp
technologies:
  - s3
tier: core
maturity: reference
evidence:
  - repo: agent-harness-next
    path: standards/first-party/csharp/references/S23.cs.txt
    kind: code
implements:
  - A25
  - A29
related:
  - C06
---
# C# — S3 Object Storage

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A25 · Object Storage](../architecture/A25-object-storage.md)
- [A29 · External Integrations](../architecture/A29-external-integrations.md)
- [S22 · Telegram and External Clients](S22-telegram-and-external-clients.md)
- [OBJ01 · S3 Multipart Upload Recovery](../architecture/technologies/s3/OBJ01-multipart-upload-recovery.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

A .NET storage port accepts an upload stream.

## Implementation Rules

1. Derive the object key from trusted ownership data.
2. Stream uploads with cancellation and track the resulting object
   version.
3. Grant downloads only after checking access to the metadata record.

## Good Example

If upload succeeds but metadata commit fails, retain an orphan candidate
for cleanup.
Compare its version with the live reference before deletion.

[View C# example for S23](references/S23.cs.txt)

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
A committed object must remain retrievable only by its authorized owner.

### A25 · Object Storage

Upload to a private key and publish the reference only after validating
content.
On metadata failure retain an orphan cleanup path.
Check ownership again when issuing download access.

Simulate a storage success followed by database rollback.
Confirm the caller cannot retrieve the orphan and scheduled cleanup
cannot remove an active object.

### A29 · External Integrations

For a long speech job claim work, commit the lease, call the model
outside the transaction and accept the result only for the current
owner.
Reconcile ambiguous provider effects by stable operation ID.

Inject a lost response after acceptance and crash before recording the
result.
Confirm recovery uses the existing operation instead of producing a
second external effect.

### Review against A25

Specify the object key, owning tenant, metadata record and upload state
machine.
Set size and media limits before consuming an unbounded stream.

Independent storage scales capacity but removes atomicity across object
and metadata writes.

## Anti-Pattern

Using the submitted filename as an object path or buffering arbitrary
files in a byte array.

## Verification

Interrupt a multipart upload and test cleanup.
Verify that a user in another tenant cannot obtain a download URL for
the same filename.
