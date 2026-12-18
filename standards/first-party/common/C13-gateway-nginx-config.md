---
id: C13
title: NGINX Gateway Configuration
audience: [architect, developer, code-review]
languages: [any]
technologies: [nginx]
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
implements: [A51, A14]
---
# NGINX Gateway Configuration

## Scope

NGINX handles requests from untrusted clients.

## Implementation Rules

1. Define limit_req_zone per traffic class.
2. Use map to select method keys and remove untrusted identity headers before proxying.

## Good Example

In the http block, map login POSTs to a trusted client address and other methods to an empty key. Apply limit_req to that zone, set limit_req_status 429 and add Retry-After on the rejection path. Clear X-Actor-Id before proxying.

```nginx
map $request_method $login_key {
    default "";
    POST $binary_remote_addr;
}
limit_req_zone $login_key zone=login:10m rate=5r/s;
server {
    location = /login {
        limit_req zone=login burst=5 nodelay;
        limit_req_status 429;
        error_page 429 = @quota;
        proxy_set_header X-Actor-Id "";
        proxy_pass http://auth;
    }
    location @quota {
        add_header Retry-After 1 always;
        return 429;
    }
}
```

## Anti-Pattern

Using a caller-supplied forwarding chain as the quota key.

## Verification

Run nginx -t. Exceed the POST budget and inspect the 429 headers. Confirm a GET remains available and the upstream sees no forged actor.
