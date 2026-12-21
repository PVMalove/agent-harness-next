---
id: C13
title: NGINX Gateway Configuration
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies:
  - nginx
tier: production
maturity: example
evidence:
  - repo: agent-harness-next
    path: issues/834
    kind: spec
implements:
  - A51
  - A14
---
# NGINX Gateway Configuration

## Scope

[N01 · System Design Reading Map](../architecture/navigation/N01-reading-map.md)

- [A14 · Service Security](../architecture/A14-service-security.md)
- [A51 · HTTP Edge and Gateway](../architecture/A51-http-edge-and-gateway.md)

A shared NGINX gateway applies method-specific limits before routing.

## Implementation Rules

1. Identify trusted proxy hops before resolving the client address.
2. Define separate limit_req_zone keys for login, reads and writes.
3. Use map to exclude other methods from a zone.
4. Set 429 explicitly, provide retry advice and strip incoming identity
   overrides.

## Good Example

In the http block, map login POSTs to a trusted client address and other
methods to an empty key.
Apply limit_req to that zone, set limit_req_status 429 and add
Retry-After on the rejection path.
Clear X-Actor-Id before proxying.

```nginx
map $request_method $login_key {
    default "";
    POST $binary_remote_addr;
}
map $http_origin $allowed_origin {
    default "";
    "https://shop.example.org" $http_origin;
}
limit_req_zone $login_key zone=login:10m rate=5r/s;
server {
    add_header Access-Control-Allow-Origin $allowed_origin always;
    add_header Vary Origin always;
    add_header X-Request-ID $request_id always;
    location = /login {
        limit_req zone=login burst=5 nodelay;
        limit_req_status 429;
        error_page 429 = @quota;
        proxy_set_header X-Actor-Id "";
        proxy_set_header X-Request-ID $request_id;
        proxy_pass http://auth;
    }
    location @quota {
        add_header Retry-After 1 always;
        add_header Access-Control-Allow-Origin $allowed_origin always;
        add_header Vary Origin always;
        add_header X-Request-ID $request_id always;
        return 429;
    }
}
```

### Shared client address

#### Arrange

Place two authenticated callers behind one trusted proxy.
Choose one expensive route and one independent lightweight route.

#### Exercise the boundary

Exhaust the first caller's expensive allowance.
Repeat with a forged forwarding header from outside the trusted proxy chain.

#### Inspect the outcome

Check denied status and retry advice.
Confirm which partition each request entered and whether the other
caller retained its assigned capacity.

### A51 · HTTP Edge and Gateway

Apply forwarded headers before selecting rate partitions.
Distinguish cacheable reads, search, strict writes, file upload and webhook ingestion.
Return retry advice only for the quota that rejected the request.

Send traffic for two clients behind a proxy.
Exhaust search quota, then check login and checkout independently.
Repeat with a forged forwarding chain from an untrusted peer.

## Anti-Pattern

Using a caller-supplied forwarding chain as the quota key.

## Verification

Run nginx -t. Compare the upstream and response request IDs.
Test allowed and foreign origins on success and 429. Only the allowed
origin gets CORS access. Test preflight at the application separately.
Send a forged actor header, concurrent requests through two trusted
addresses and an unrelated read.
Check upstream headers, limits and Retry-After separately.
