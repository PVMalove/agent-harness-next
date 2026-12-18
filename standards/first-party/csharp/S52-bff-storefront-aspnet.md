---
id: S52
title: C# — ASP.NET Core Storefront BFF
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
    path: standards/first-party/csharp/references/S52.cs.txt
    kind: code
implements:
  - A61
related:
  - C06
---
# C# — ASP.NET Core Storefront BFF

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [SD02 · Cascading Failure and Retry Amplification](../architecture/system-design/SD02-cascading-failure-and-retry-amplification.md)
- [CA03 · HTTP Shared Caches and Private Representations](../architecture/cache/CA03-http-shared-caches-and-private-representations.md)
- [A61 · BFF and Client Edge](../architecture/A61-bff-and-client-edge.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

An ASP.NET Core storefront combines web and native traffic.

## Implementation Rules

1. Separate browser session handling from mobile bearer authentication.
2. Exchange credentials for the downstream audience.
3. Bound fan-out by the incoming deadline and charge retries to a shared
   rolling budget.

## Good Example

A product page requires catalog data but may omit recommendations under
its contract.
Count original calls and retries in the same time window so idle traffic
cannot accumulate unlimited retry credit.

[View C# example for S52](references/S52.cs.txt)

### Partial page assembly

#### Arrange

Identify the components required for a valid page and optional sections
that may degrade.
Allocate a common request deadline.

#### Exercise the boundary

Delay an optional dependency, then repeat with a required dependency
delayed.
Record the response and downstream attempt count.

#### Inspect the outcome

Only the documented optional section can disappear on timeout.
Required failures use the public error contract and stop remaining
unnecessary work.

### A61 · BFF and Client Edge

For web traffic use an HttpOnly session cookie, CSRF checks and
authenticated encryption for server-side session material.
For mobile traffic validate bearer credentials.
Split essential data from optional enrichment.
Size the retry budget from measured headroom.
The example allows five retries per hundred original calls.

Make an optional dependency fail, then fail a required authorization
check.
Only the former permits a degraded response.
Count original reads and retries over the same window.

### Review against A61

Put client-specific session management and aggregation at the edge.
Keep order rules, prices and resource authorization with the owning
services.

Client-specific edges reduce round trips but duplicate compatibility
work.

### Regression check

Rotate the window at a defined boundary.
For 200 original calls verify only 10 retries.
Test tampered AES-256-GCM session data and missing CSRF proof.

## Anti-Pattern

Giving each downstream call a fresh retry allowance or accepting cookie
authentication for a CSRF-sensitive action without a check.

## Verification

Expire the window with a fake clock.
Check response semantics for a required dependency failure, optional
timeout and exhausted retry allowance.
