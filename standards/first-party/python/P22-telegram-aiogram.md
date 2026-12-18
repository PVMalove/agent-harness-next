---
id: P22
title: Python — Telegram Updates with aiogram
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
    path: standards/first-party/python/references/P22.py.txt
    kind: code
implements:
  - A29
related:
  - C06
---
# Python — Telegram Updates with aiogram

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A29 · External Integrations](../architecture/A29-external-integrations.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [P23 · S3 Object Storage](P23-object-storage-s3-client.md)
- [P24 · Speech Recognition with Whisper](P24-stt-whisper-adapter.md)

An aiogram adapter receives Telegram updates.

## Implementation Rules

1. When an aiogram integration is selected, keep bot and update objects
   in the adapter.
2. Translate commands into application inputs with verified chat
   ownership.
3. Deduplicate by bot and update ID in the durable transaction.
4. Use FSM storage only for transient conversation progress.

## Good Example

A webhook and a polling importer may deliver the same update during
migration.
Use one active source and the same inbox key.
A callback from another bot with the same numeric update ID is
independent.
Do not put the bot token in a loggable URL.

[View Python example for P22](references/P22.py.txt)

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

Replay the same update twice, then send the same number for a different
bot.
Expect one command per bot.

## Anti-Pattern

Recording payment status only in a conversation state that expires.

## Verification

Replay a text update, a non-message update and a callback after the
dialogue state expires.
Check a durable grant cannot be created twice.
Verify the handler rejects an unauthorized chat.
