---
id: CA03
title: HTTP Shared Caches and Private Representations
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: []
tier: production
maturity: theory-only
evidence: []
related:
  - A51
---
# HTTP Shared Caches and Private Representations

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [T11 · HLS Segment Publication and Playlist Consistency](../technologies/T11-hls-segment-publication-and-playlist-consistency.md)
- [CA02 · Client-Side Cache Invalidation and Reconnection](CA02-client-side-cache-invalidation-and-reconnection.md)

An edge cache serves public catalog responses while the
same origin also returns personalized prices.
Define eligibility, cache keys and validators before
enabling shared reuse.

See [A51 · HTTP Edge and Gateway](../A51-http-edge-and-gateway.md).

## Normative Rules

- The origin must separate public content from private
  data.
- It must declare which request fields affect a selected
  representation.
- The edge must honor storage restrictions and variation
  rules.
- Conditional responses must enforce authorization before
  returning a validation result.

## Boundary Constraints

Private responses must not enter a shared cache.
Use no-store when storage itself is prohibited.
The no-cache directive permits storage but requires
validation before reuse.
Changing a directive cannot recall a previously stored
response that is still served without contacting the
origin.

## Example

```text
GET /public/items/7
Cache-Control: public, max-age=30, s-maxage=120
Vary: Accept-Language
ETag: "item-7-en-v9"
```

The illustrative response has a separate shared freshness
lifetime.
The validator identifies the selected language and
revision.
For account-specific prices use a separate protected route
with a restrictive policy.
Never assume a session cookie automatically disables
shared caching.

### Failure exercise

Request the English and French public variants through the
same cache.
Repeat with a conditional request after the price changes.
Then exercise the account route as two authenticated users
and as an anonymous caller.

### Recovery and acceptance

Verify that each public hit selects the correct variant
and that the old validator cannot produce a false 304.
If a private representation leaked, disable reuse, purge
affected keys and verify every serving layer before
reopening traffic.

## Trade-offs

More variation dimensions reduce reuse and can increase
cache size.
A separate public resource makes eligibility easier to
review.
Short freshness periods increase revalidation traffic and
require sufficient origin capacity.

## Verification Signals

- Inspect Age, response directives, validators and origin
  request counts.
- Repeat with an unsupported language and a changed
  permission.
- Verify that shared hits never carry another user's price
  or session headers.

### Technical reference

[HTTP Shared Caches and Private Representations — source documentation](https://www.rfc-editor.org/rfc/rfc9111.html)

## Anti-Patterns

- Using Vary as an authorization check.
- Marking an authenticated response public merely because
  the route path is identical for all users.
