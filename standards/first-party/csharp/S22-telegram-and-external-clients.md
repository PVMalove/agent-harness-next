---
id: S22
title: C# — Telegram and External Clients
audience:
  - developer
  - code-review
languages:
  - csharp
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S22.cs.txt
    kind: code
implements:
  - A29
related:
  - C06
---
# C# — Telegram and External Clients

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A29 · External Integrations](../architecture/A29-external-integrations.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [S23 · S3 Object Storage](S23-object-storage-s3-client.md)
- [S34 · gRPC Between Services](S34-grpc-between-services.md)

A typed HTTP client sends notifications to Telegram or another
provider.

## Implementation Rules

1. Wrap the external SDK behind a typed port.
2. Limit request duration and classify provider responses
   before retrying.
3. Keep access tokens out of URLs recorded by HTTP
   diagnostics.

## Good Example

A send request times out after submission.
Persist an unknown outcome and use a provider receipt or
reconciliation path before sending the same notification
again.

[View C# example for S22](references/S22.cs.txt)

### Ambiguous provider timeout

#### Arrange

Send a request with a stable operation key and arrange for the
provider to accept it before the connection drops.

#### Exercise the boundary

Read the remote receipt or status by the same key.
If lookup is unavailable, keep the operation explicitly
unresolved.

#### Inspect the outcome

Reconcile before resubmission.
Compare provider receipts and local completion records to
exclude a second external effect.

### A29 · External Integrations

For a long speech job claim work, commit the lease, call the
model outside the transaction and accept the result only for
the current owner.
Reconcile ambiguous provider effects by stable operation ID.

Inject a lost response after acceptance and crash before
recording the result.
Confirm recovery uses the existing operation instead of
producing a second external effect.

### Review against A29

Define a port for each provider capability and a bounded
request lifetime.
Distinguish permanent rejection, throttling, temporary outage
and unknown completion.

An adapter costs mapping code but lets the application treat
provider outages consistently.

### Regression check

Use a fake HttpMessageHandler to return a 429, cancellation
and connection loss.
Check retry advice, redaction and duplicate protection.

## Anti-Pattern

Logging a bot token embedded in the request URI or repeating a
send after an ambiguous timeout.

## Verification

Simulate throttling, malformed success and a lost response.
Record outbound attempt counts and verify that logs contain no
bot token.
