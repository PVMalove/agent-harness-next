---
id: A15
title: Real-Time Updates
audience:
  - architect
  - code-review
languages:
  - any
technologies: [websocket]
tier: core
maturity: example
evidence:
  - repo: agent-harness-next
    path: issues/834
    kind: spec
related:
  - A47
---
# Real-Time Updates

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A47 · Consistency Model](A47-consistency-model.md)
- [WS01 · WebSocket Reconnect and Resume](technologies/websocket/WS01-reconnect-and-resume.md)

A client subscribes to live state changes.

## Normative Rules

1. Define an authenticated subscription, a stream revision and
   an authoritative state query.
2. Decide what happens to a live connection after logout, role
   change and token expiry.

## Boundary Constraints

Authorize connection and subscription.
Check current local authorization before sensitive delivery.
Use key refresh and revocation signals to avoid a synchronous
identity call for every WebSocket frame.

## Example

```json
{"type":"stock_changed","sku":"blue-7","revision":13}
```

### Reconnect during a change

#### Arrange

Record the last observed sequence for a subscribed client.
Disconnect while two more changes commit.

#### Exercise the boundary

Reconnect with the cursor and repeat the last delivery.
If the cursor is outside retention, request a fresh snapshot.

#### Inspect the outcome

Compare the reconstructed view with an authoritative read.
Duplicate or delayed notifications cannot regress its
revision.

### A47 · Consistency Model

A search result can display delayed availability.
Reservation rechecks the current quantity on the writer.
After accepting a change, expose an operation status or a
revision until the read model catches up.

Pause the projection and submit the same request twice.
Verify that a stale view can never authorize a second debit,
reservation or access grant.

### Design review

Authenticate each subscription.
Include an entity ID and revision in every notification and
support snapshot recovery.

A socket delivers hints.
The owning service remains authoritative for state and access.

Reconnect after missing revision 12 and receiving 13 twice.
Recover one current view.

## Trade-offs

Small notifications save bandwidth but require a read after a
gap.

## Verification Signals

Revoke a connected user and advance beyond the documented
invalidation window.
Confirm that restricted updates stop without waiting for the
next reconnect.

## Anti-Patterns

Assuming every connected client sees every update exactly
once.
