---
id: A29
title: External Integrations
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A29.py.txt
    kind: code
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A29.cs.txt
    kind: code
related:
  - A45
---
# External Integrations

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A45 · Resilience Patterns](A45-resilience-patterns.md)

An external provider handles storage, speech or notifications.

## Normative Rules

1. Define a port for each provider capability and a bounded request
   lifetime.
2. Distinguish permanent rejection, throttling, temporary outage and
   unknown completion.

## Boundary Constraints

For a long speech job claim work, commit the lease, call the model
outside the transaction and accept the result only for the current
owner.
Reconcile ambiguous provider effects by stable operation ID.

## Example

[Python](references/A29.py.txt) · [C#](references/A29.cs.txt)

### Ambiguous provider timeout

#### Arrange

Send a request with a stable operation key and arrange for the
provider to accept it before the connection drops.

#### Exercise the boundary

Read the remote receipt or status by the same key.
If lookup is unavailable, keep the operation explicitly unresolved.

#### Inspect the outcome

Reconcile before resubmission.
Compare provider receipts and local completion records to exclude a
second external effect.

### S22 · C# — Telegram and External Clients

Wrap the external SDK behind a typed port.
Limit request duration and classify provider responses before
retrying.
Keep access tokens out of URLs recorded by HTTP diagnostics.

### P22 · Python — Telegram Updates with aiogram

When an aiogram integration is selected, keep bot and update objects
in the adapter.
Translate commands into application inputs with verified chat
ownership.
Deduplicate by bot and update ID in the durable transaction.
Use FSM storage only for transient conversation progress.

### S23 · C# — S3 Object Storage

Derive the object key from trusted ownership data.
Stream uploads with cancellation and track the resulting object
version.
Grant downloads only after checking access to the metadata record.

## Trade-offs

An adapter costs mapping code but lets the application treat provider
outages consistently.

## Verification Signals

Inject a lost response after acceptance and crash before recording the
result.
Confirm recovery uses the existing operation instead of producing a
second external effect.

## Anti-Patterns

Retrying every provider exception in both SDK and handler.
