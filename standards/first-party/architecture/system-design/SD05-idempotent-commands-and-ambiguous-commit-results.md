---
id: SD05
title: Idempotent Commands and Ambiguous Commit Results
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: []
tier: highload
maturity: theory-only
evidence: []
related:
  - A10
---
# Idempotent Commands and Ambiguous Commit Results

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [BR02 · Kafka Replay and External Side Effects](../brokers/BR02-kafka-replay-and-external-side-effects.md)
- [T06 · PostgreSQL Logical Decoding and CDC Checkpoints](../technologies/T06-postgresql-logical-decoding-and-cdc-checkpoints.md)

A client can retry a write after losing its response.
Specify what constitutes the same request and which
durable outcome the service can safely return without
repeating the operation.

See [A10 · Outbox, Inbox and Idempotency](../A10-outbox-inbox-idempotency.md).

## Normative Rules

- The owner must scope a client key to the verified
  caller, tenant and operation.
- Derive a fingerprint from the immutable command
  inputs using a documented canonical representation.
- The store must enforce uniqueness under concurrency
  and persist the accepted outcome with the effect.

## Boundary Constraints

A mutable cart snapshot is not a fingerprint of the
original request.
Check a completed replay before quoting a changed
cart.
Repeat the check inside the write transaction after
acquiring ownership.
Recheck access before disclosing a stored response.

## Example

```text
key = tenant 7 + actor 9 + checkout + request K
fingerprint = cart ID + requested revision + selected delivery
first commit = order 81 + key K + outbox fact
response lost -> matching replay returns order 81
```

A changed delivery option with the same key is a
conflict.
A new key for the same cart still needs the domain's
duplicate checkout guard.
For pending asynchronous work return its operation
identity and a status route rather than starting
another job.

### Failure exercise

Race two identical requests on separate hosts.
Delay the first after commit and time out its client.
Change the cart and make the quote dependency
unavailable before repeating the original request.
Attempt a different payload with the old key.

### Recovery and acceptance

The matching request resolves the original order
without provider access.
The conflicting payload cannot reuse its response.
Reconcile an ambiguous external effect through the
provider's own operation identity.
A local transaction cannot roll back a remote
acceptance.

## Trade-offs

Longer retention increases storage and privacy cost.
Short retention limits the safe replay window.
Publish the window and decide how to handle older
requests when duplicate effects are unacceptable.

## Verification Signals

- Compare order count, replay ledger, provider
  receipts and outgoing facts after every fault.
- Test a repeated key under another tenant and a
  revoked principal.
- Verify cleanup around the supported retry horizon.

### Technical reference

[Idempotent Commands and Ambiguous Commit Results — source documentation](https://docs.stripe.com/api/idempotent_requests)

## Anti-Patterns

- Accepting the same key with changed parameters.
- Returning a cached success before authorization or
  retrying payment because the response was lost.
