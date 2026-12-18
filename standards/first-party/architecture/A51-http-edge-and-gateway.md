---
id: A51
title: HTTP Edge and Gateway
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related:
  - A14
---
# HTTP Edge and Gateway

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A14 · Service Security](A14-service-security.md)

An ingress proxy fronts multiple services.

- [CA03 · HTTP Shared Caches and Private Representations](cache/CA03-http-shared-caches-and-private-representations.md)

## Normative Rules

1. Separate public client routes, health traffic and internal RPC.
2. Strip caller-supplied identity metadata and trust forwarded addresses
   only from configured proxies.

## Boundary Constraints

Apply forwarded headers before selecting rate partitions.
Distinguish cacheable reads, search, strict writes, file upload and
webhook ingestion.
Return retry advice only for the quota that rejected the request.

## Example

```nginx
location /orders/ {
    proxy_set_header X-Actor-Id "";
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_pass http://orders;
}
```

### Shared client address

#### Arrange

Place two authenticated callers behind one trusted proxy.
Choose one expensive route and one independent lightweight route.

#### Exercise the boundary

Exhaust the first caller's expensive allowance.
Repeat with a forged forwarding header from outside the trusted proxy
chain.

#### Inspect the outcome

Check denied status and retry advice.
Confirm which partition each request entered and whether the other
caller retained its assigned capacity.

### S41 · C# — ASP.NET Core Rate Limiting

Trust forwarded headers only from configured proxies.
Partition limits by an authenticated identity or a trusted network key.
Attach named policies to route groups after routing and identity
resolution.

### C13 · NGINX Gateway Configuration

Identify trusted proxy hops before resolving the client address.
Define separate limit_req_zone keys for login, reads and writes.
Use map to exclude other methods from a zone.
Set 429 explicitly, provide retry advice and strip incoming identity
overrides.

### A14 · Service Security

Separate browser session validation from delegated service credentials.
Verify signed tokens locally against trusted issuer keys.
Bind any owner proof to the intended operation and reject replay under
the project's nonce policy.

Test a valid signature with the wrong audience, an absent scope and a
forged actor header.
Reject all before data mutation.

## Trade-offs

Central limits protect capacity but can unfairly group clients behind
one address.

## Verification Signals

Send traffic for two clients behind a proxy.
Exhaust search quota, then check login and checkout independently.
Repeat with a forged forwarding chain from an untrusted peer.

## Anti-Patterns

Treating an internal route prefix as authentication.
