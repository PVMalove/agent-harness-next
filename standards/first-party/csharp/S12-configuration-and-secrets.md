---
id: S12
title: C# — Configuration and Secrets
audience:
  - developer
  - code-review
languages:
  - csharp
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S12.cs.txt
    kind: code
implements:
  - A14
  - A24
related:
  - C06
---
# C# — Configuration and Secrets

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A14 · Service Security](../architecture/A14-service-security.md)
- [A24 · Configuration and Secrets](../architecture/A24-configuration-and-secrets.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [S01 · Solution Layout](S01-solution-layout.md)

A .NET host reads configuration from several providers.

## Implementation Rules

1. Bind one options type per adapter.
2. Validate required settings on startup for the selected process role.
3. Resolve credentials through deployment configuration and redact
   option values in diagnostics.

## Good Example

The migrator needs a schema connection.
Starting the API with a runtime connection must succeed without
migration credentials.
An empty required endpoint must fail before readiness.

[View C# example for S12](references/S12.cs.txt)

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

### A14 · Service Security

Separate browser session validation from delegated service credentials.
Verify signed tokens locally against trusted issuer keys.
Bind any owner proof to the intended operation and reject replay under
the project's nonce policy.

Test a valid signature with the wrong audience, an absent scope and a
forged actor header.
Reject all before data mutation.

### A24 · Configuration and Secrets

Read reloadable values at the operation boundary.
A singleton that captures an options monitor value once ignores
subsequent changes.
Build replacement clients safely before retiring active connections.

Replace the test credential without restarting the whole platform.
Verify the next eligible operation sees the rotated value and inspect
validation failures for disclosure.

### Review against A14

Identify the caller, the calling service, the token audience and the
resource owner for each operation.
Reject any identity assertion that crossed an untrusted boundary without
verification.

Local verification avoids a remote lookup but requires key refresh and a
revocation policy.

## Anti-Pattern

Committing connection credentials in appsettings.Production.json or
logging the complete bound object.

## Verification

Start every host with only its own settings.
Capture startup errors and check that they identify missing keys without
printing connection strings.
