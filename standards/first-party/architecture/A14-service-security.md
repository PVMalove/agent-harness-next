---
id: A14
title: Service Security
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A14.py.txt
    kind: code
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A14.cs.txt
    kind: code
related:
  - A64
---
# Service Security

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A64 · OIDC Token Exchange and Zero Trust](A64-oidc-token-exchange-and-zero-trust.md)
- [C13 · NGINX Gateway Configuration](../common/C13-gateway-nginx-config.md)

A user request crosses a service boundary.

## Normative Rules

1. Identify the caller, the calling service, the token audience and the
   resource owner for each operation.
2. Reject any identity assertion that crossed an untrusted boundary
   without verification.

## Boundary Constraints

Separate browser session validation from delegated service credentials.
Verify signed tokens locally against trusted issuer keys.
Bind any owner proof to the intended operation and reject replay under
the project's nonce policy.

## Example

[Python](references/A14.py.txt) · [C#](references/A14.cs.txt)

### A valid token for another audience

#### Arrange

Provision a caller authorized for service A and a separate audience for
service B.
Keep the issuer identical.

#### Exercise the boundary

Call B with the token for A and then with a correctly scoped token
lacking the required permission.

#### Inspect the outcome

Distinguish authentication failure from authorization denial.
Neither attempt may enter the protected handler.

### S12 · C# — Configuration and Secrets

Bind one options type per adapter.
Validate required settings on startup for the selected process role.
Resolve credentials through deployment configuration and redact option
values in diagnostics.

### P12 · Python — Configuration with Pydantic Settings

Define validated BaseSettings per role.
Map the service prefix explicitly with SettingsConfigDict.
Read mounted credentials through secret settings and expose them only to
the client factory.
Build database connection URLs from components with URL.create.
Validate bounds for pool sizes, concurrency and timeouts before opening
sockets.

### C13 · NGINX Gateway Configuration

Identify trusted proxy hops before resolving the client address.
Define separate limit_req_zone keys for login, reads and writes.
Use map to exclude other methods from a zone.
Set 429 explicitly, provide retry advice and strip incoming identity
overrides.

## Trade-offs

Local verification avoids a remote lookup but requires key refresh and a
revocation policy.

## Verification Signals

Test a valid signature with the wrong audience, an absent scope and a
forged actor header.
Reject all before data mutation.

## Anti-Patterns

Trusting a public X-User-Id header.
