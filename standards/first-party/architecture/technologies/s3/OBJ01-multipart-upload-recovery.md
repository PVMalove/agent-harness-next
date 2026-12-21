---
id: OBJ01
title: S3 Multipart Upload Recovery
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [s3]
tier: production
maturity: theory-only
evidence: []
related: [A25, DB09]
---
# S3 Multipart Upload Recovery

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Resume a large S3 upload after the client
loses connectivity or the completion
response.

### Related mechanisms

- [A25 · Object Storage](../../A25-object-storage.md)
- [DB09 · Backup Restore Drills](../../databases/DB09-backup-restore-drills.md)

## Normative Rules

- Persist the upload ID, object key and
  expected content identity.
- Record each successful part number and
  ETag.
- Complete using the ordered manifest.

## Boundary Constraints

Replacing a part number replaces its previous
data.

A multipart ETag is not a universal content
checksum.

Incomplete uploads consume billed storage.

## Example

```sh
aws s3api list-parts --bucket example-bucket \
  --key exports/run42 --upload-id "$UPLOAD_ID"
```

Interrupt the third part of a fixture upload.

Compare the local manifest with the paginated
listing.

Resend uncertain parts from the same
immutable source and record the latest
receipts.

### Decision table

| Observation | Action |
| --- | --- |
| Part receipt missing | Reconcile or resend the same bytes |
| Completion reply lost | Verify destination identity first |

### Operational response

After an ambiguous completion inspect the
intended object version, size and checksum
before retrying.

Abort abandoned uploads after active senders
stop.

## Trade-offs

Larger parts reduce request count but
increase retransmission cost.

Parallel parts need a bounded memory budget.

## Verification Signals

Restart the uploader, verify the final
checksum and confirm no abandoned upload
remains for the test key.

### Technical reference

[S3 Multipart Upload Recovery — docs.aws.amazon.com](https://docs.aws.amazon.com/AmazonS3/latest/userguide/mpuoverview.html)

## Anti-Patterns

Completing an upload from stale part receipts
after replacing the source.
