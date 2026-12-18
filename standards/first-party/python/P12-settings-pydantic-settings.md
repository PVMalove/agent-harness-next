---
id: P12
title: Python — Configuration with Pydantic Settings
audience:
  - developer
  - code-review
languages:
  - python
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P12.py.txt
    kind: code
implements:
  - A14
  - A24
related:
  - C06
---
# Python — Configuration with Pydantic Settings

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A14 · Service Security](../architecture/A14-service-security.md)
- [A24 · Configuration and Secrets](../architecture/A24-configuration-and-secrets.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [P01 · Project Layout](P01-project-layout.md)

A service loads settings and database credentials.

## Implementation Rules

1. Define validated BaseSettings per role.
2. Map the service prefix explicitly with SettingsConfigDict.
3. Read mounted credentials through secret settings and expose them only
   to the client factory.
4. Build database connection URLs from components with URL.create.
5. Validate bounds for pool sizes, concurrency and timeouts before
   opening sockets.

## Good Example

A password containing a slash or an at sign must be passed as an
individual URL component.
A missing required secret stops only the host that uses it.
Use separate identities for migration and runtime access.

[View Python example for P12](references/P12.py.txt)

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

Logging a model dump after manually unwrapping SecretStr.

## Verification

Inject a fake secret containing reserved URL characters.
Check correct parsing, precedence between settings sources and absence
of the value in repr, logs, validation errors and exception output.
