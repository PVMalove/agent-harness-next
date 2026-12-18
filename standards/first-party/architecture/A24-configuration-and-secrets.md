---
id: A24
title: Configuration and Secrets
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
    path: standards/first-party/architecture/references/A24.py.txt
    kind: code
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A24.cs.txt
    kind: code
related:
  - A14
---
# Configuration and Secrets

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A14 · Service Security](A14-service-security.md)

Hosts load configuration and credentials at startup or rotation.

## Normative Rules

1. Define configuration ownership, validation time and reload policy per
   setting.
2. Separate deployment settings, credentials and runtime overrides.
3. Mount only secrets used by that host.

## Boundary Constraints

Read reloadable values at the operation boundary.
A singleton that captures an options monitor value once ignores
subsequent changes.
Build replacement clients safely before retiring active connections.

## Example

[Python](references/A24.py.txt) · [C#](references/A24.cs.txt)

### Rotating a credential

#### Arrange

Create a replacement credential scoped to one role.
Validate connectivity without printing either secret.

#### Exercise the boundary

Switch a single instance and force a new connection.
Retire old pools before revoking the previous credential.

#### Inspect the outcome

Reconnect every affected role.
Inspect redacted startup failures and ensure the retired credential no
longer opens a connection.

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

### A14 · Service Security

Separate browser session validation from delegated service credentials.
Verify signed tokens locally against trusted issuer keys.
Bind any owner proof to the intended operation and reject replay under
the project's nonce policy.

Test a valid signature with the wrong audience, an absent scope and a
forged actor header.
Reject all before data mutation.

## Trade-offs

Late resolution enables rotation but needs an explicit client refresh
policy.

## Verification Signals

Replace the test credential without restarting the whole platform.
Verify the next eligible operation sees the rotated value and inspect
validation failures for disclosure.

## Anti-Patterns

Printing the full environment to diagnose startup.
