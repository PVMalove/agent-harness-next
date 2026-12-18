---
id: S41
title: C# — ASP.NET Core Rate Limiting
audience:
  - developer
  - code-review
languages:
  - csharp
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S41.cs.txt
    kind: code
implements:
  - A51
related:
  - C06
---
# C# — ASP.NET Core Rate Limiting

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [T10 · Envoy Upstream Circuit Breaking and Pool Limits](../architecture/technologies/T10-envoy-upstream-circuit-breaking-and-pool-limits.md)
- [SD01 · Admission Control and Tenant Fairness](../architecture/system-design/SD01-admission-control-and-tenant-fairness.md)
- [A51 · HTTP Edge and Gateway](../architecture/A51-http-edge-and-gateway.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

ASP.NET Core limits public requests behind a proxy.

## Implementation Rules

1. Trust forwarded headers only from configured proxies.
2. Partition limits by an authenticated identity or a trusted
   network key.
3. Attach named policies to route groups after routing and
   identity resolution.

## Good Example

A costly search and a session refresh can require different
limits.
Keep the refresh path available when one caller exhausts a search
quota.
Return 429 for a denied admission.

[View C# example for S41](references/S41.cs.txt)

### Shared client address

#### Arrange

Place two authenticated callers behind one trusted proxy.
Choose one expensive route and one independent lightweight route.

#### Exercise the boundary

Exhaust the first caller's expensive allowance.
Repeat with a forged forwarding header from outside the trusted
proxy chain.

#### Inspect the outcome

Check denied status and retry advice.
Confirm which partition each request entered and whether the other
caller retained its assigned capacity.

### A51 · HTTP Edge and Gateway

Apply forwarded headers before selecting rate partitions.
Distinguish cacheable reads, search, strict writes, file upload
and webhook ingestion.
Return retry advice only for the quota that rejected the request.

Send traffic for two clients behind a proxy.
Exhaust search quota, then check login and checkout independently.
Repeat with a forged forwarding chain from an untrusted peer.

### Review against A51

Separate public client routes, health traffic and internal RPC.
Strip caller-supplied identity metadata and trust forwarded
addresses only from configured proxies.

Central limits protect capacity but can unfairly group clients
behind one address.

### Regression check

Exceed the login limit behind a known proxy and a direct
connection.
Verify spoofed values do not change the quota and probes still
work.

## Anti-Pattern

Trusting arbitrary X-Forwarded-For values as partition keys or
sharing login capacity with health checks.

## Verification

Spoof a forwarded address from an untrusted peer.
Burst two identities and confirm that one exhausted partition does
not consume the other allowance.
