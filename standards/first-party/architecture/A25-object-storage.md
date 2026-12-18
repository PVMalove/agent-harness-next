---
id: A25
title: Object Storage
audience:
  - architect
  - code-review
languages:
  - any
technologies:
  - s3
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related:
  - A29
---
# Object Storage

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [T11 · HLS Segment Publication and Playlist Consistency](technologies/T11-hls-segment-publication-and-playlist-consistency.md)
- [CA03 · HTTP Shared Caches and Private Representations](cache/CA03-http-shared-caches-and-private-representations.md)
- [A29 · External Integrations](A29-external-integrations.md)

A service accepts large user objects.

## Normative Rules

1. Specify the object key, owning tenant, metadata record and upload
   state machine.
2. Set size and media limits before consuming an unbounded stream.

## Boundary Constraints

Upload to a private key and publish the reference only after validating
content.
On metadata failure retain an orphan cleanup path.
Check ownership again when issuing download access.

## Example

```json
{"key":"tenant7/objects/93","size":8192,"state":"pending","owner":"tenant7"}
```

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

### S23 · C# — S3 Object Storage

Derive the object key from trusted ownership data.
Stream uploads with cancellation and track the resulting object version.
Grant downloads only after checking access to the metadata record.

### P23 · Python — S3 Object Storage

Expose put, get and delete through a service port.
Keep the bucket private and derive an opaque key from trusted tenant and
object IDs.
Check size and type before publication and use bounded streaming.
Manage the async S3 client through a resource provider or isolate a
blocking SDK behind a bounded adapter.

### A29 · External Integrations

For a long speech job claim work, commit the lease, call the model
outside the transaction and accept the result only for the current
owner.
Reconcile ambiguous provider effects by stable operation ID.

Inject a lost response after acceptance and crash before recording the
result.
Confirm recovery uses the existing operation instead of producing a
second external effect.

## Trade-offs

Independent storage scales capacity but removes atomicity across object
and metadata writes.

## Verification Signals

Simulate a storage success followed by database rollback.
Confirm the caller cannot retrieve the orphan and scheduled cleanup
cannot remove an active object.

## Anti-Patterns

Using an untrusted filename as the storage key.
