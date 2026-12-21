---
id: WS01
title: WebSocket Reconnect and Resume
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [websocket]
tier: production
maturity: theory-only
evidence: []
related: [A15, SD05]
---
# WebSocket Reconnect and Resume

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Resume authorized WebSocket notifications after a
client loses its connection.

### Related mechanisms

- [A15 · Real-Time Updates](../../A15-realtime-updates.md)
- [SD05 · Idempotent Commands and Ambiguous Commit Results](../../system-design/SD05-idempotent-commands-and-ambiguous-commit-results.md)

## Normative Rules

- Define an application cursor per subscription.
- Reauthorize every reconnect.
- Bound replay retention and reconnect attempts with
  randomized backoff.

## Boundary Constraints

The WebSocket protocol provides transport framing.

It supplies no durable replay cursor.

A successful handshake alone cannot establish
continuity.

## Example

```text
client: subscribe orders after 140
server: replay 141 through 145
server: live events from 146
```

Capture a high watermark while registering live
delivery.

Buffer later events until replay completes.

Deduplicate overlap by stream identity and sequence.

### Decision table

| Observation | Action |
| --- | --- |
| Cursor within retention | Replay the missing interval |
| Cursor expired | Fetch a consistent snapshot |

### Operational response

If the cursor expired, fetch a snapshot with a
matching watermark.

Drop queued private events when authorization
changes.

Limit per-client buffer growth.

## Trade-offs

Long replay windows simplify recovery but increase
retained history.

A snapshot can cost more bandwidth than a short
replay.

## Verification Signals

Disconnect during the replay boundary and revoke
access before a second reconnect.

Verify continuity for authorized clients and no
disclosure after revocation.

### Technical reference

[WebSocket Reconnect and Resume — www.rfc-editor.org](https://www.rfc-editor.org/rfc/rfc6455.html)

## Anti-Patterns

Reusing a cursor across tenants or assuming that TCP
reconnect recovers lost notifications.
