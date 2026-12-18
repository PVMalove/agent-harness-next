---
id: A61
title: BFF and Client Edge
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A61.py.txt
    kind: code
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A61.cs.txt
    kind: code
related:
  - A51
---
# BFF and Client Edge

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A51 · HTTP Edge and Gateway](A51-http-edge-and-gateway.md)

Web and native clients need different representations or
credentials.

## Normative Rules

1. Put client-specific session management and aggregation at the
   edge.
2. Keep order rules, prices and resource authorization with the
   owning services.

## Boundary Constraints

For web traffic use an HttpOnly session cookie, CSRF checks and
authenticated encryption for server-side session material.
For mobile traffic validate bearer credentials.
Split essential data from optional enrichment.
Size the retry budget from measured headroom.
The example allows five retries per hundred original calls.

## Example

[Python](references/A61.py.txt) · [C#](references/A61.cs.txt)

### Partial page assembly

#### Arrange

Identify the components required for a valid page and optional
sections that may degrade.
Allocate a common request deadline.

#### Exercise the boundary

Delay an optional dependency, then repeat with a required dependency
delayed.
Record the response and downstream attempt count.

#### Inspect the outcome

Only the documented optional section can disappear on timeout.
Required failures use the public error contract and stop remaining
unnecessary work.

### S52 · C# — ASP.NET Core Storefront BFF

Separate browser session handling from mobile bearer authentication.
Exchange credentials for the downstream audience.
Bound fan-out by the incoming deadline and charge retries to a
shared rolling budget.

### A51 · HTTP Edge and Gateway

Apply forwarded headers before selecting rate partitions.
Distinguish cacheable reads, search, strict writes, file upload and
webhook ingestion.
Return retry advice only for the quota that rejected the request.

Send traffic for two clients behind a proxy.
Exhaust search quota, then check login and checkout independently.
Repeat with a forged forwarding chain from an untrusted peer.

## Trade-offs

Client-specific edges reduce round trips but duplicate compatibility
work.

## Verification Signals

Make an optional dependency fail, then fail a required authorization
check.
Only the former permits a degraded response.
Count original reads and retries over the same window.

## Anti-Patterns

Embedding order pricing policy in the storefront aggregator.
