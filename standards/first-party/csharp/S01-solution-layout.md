---
id: S01
title: C# — Solution Layout
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S01.cs.txt
    kind: code
implements: [A02]
related: [C06]
---
# C# — Solution Layout

## Scope

[N04 · C# map](navigation/N04-reading-map.md) · [A02 · Layout](../architecture/A02-repository-layout.md) · [S56 · Architecture tests](S56-architecture-tests-reflection-dotnet.md)

A .NET service has several hosts and reusable libraries.

## Implementation Rules

1. Use one solution under backend/. Pin the SDK in global.json and keep common target, nullable and analyzer settings in Directory.Build.props. Put central package versions in Directory.Packages.props.
2. Group the projects of one service under `services/<Service>/src/{Core,Infrastructure,Hosts}`. Use the solution prefix and service name consistently. Do not flatten these zones into peer projects under src/.
3. Keep the domain free of EF Core and ASP.NET Core. Reference it from Application. Give each outbound adapter its own project when it needs a different dependency or credential boundary.
4. Build one executable per process. Compose only the dependencies that the process needs. Keep migrations and broker delivery out of the HTTP entry point.
5. Put service tests beside src/. Reserve backend/tests/ for cross-service and shared infrastructure tests.


## Good Example

Replace Store with the solution prefix. The Identity example separates database access, external account administration and broker delivery.

```text
backend/
├── README.md
├── Store.sln
├── global.json
├── Directory.Build.props
├── Directory.Packages.props
├── libs/
│   ├── Store.Kernel.Domain/
│   ├── Store.Kernel.Platform/
│   ├── Store.Contracts.Grpc/
│   ├── Store.Order.Contracts/
│   ├── Store.Persistence.Postgres/
│   ├── Store.Persistence.SqlServer/
│   ├── Store.Messaging.Kafka/
│   ├── Store.Messaging.RabbitMq/
│   ├── Store.Security.Identity/
│   ├── Store.Observability.Core/
│   ├── Store.Observability/
│   └── Store.TestSupport/
├── services/
│   └── Identity/
│       ├── README.md
│       ├── Dockerfile
│       ├── keycloak/
│       ├── k8s/
│       ├── helm/
│       ├── ci/
│       ├── src/
│       │   ├── Core/
│       │   │   ├── Store.Identity.Domain/
│       │   │   │   ├── Aggregates/
│       │   │   │   ├── DomainEvents/
│       │   │   │   ├── Repositories/
│       │   │   │   ├── Snapshots/
│       │   │   │   ├── UnitOfWork/
│       │   │   │   └── ValueObjects/
│       │   │   └── Store.Identity.Application/
│       │   │       ├── Abstractions/
│       │   │       ├── Deactivation/
│       │   │       ├── Decorators/
│       │   │       ├── Profile/
│       │   │       └── Inject.cs
│       │   ├── Infrastructure/
│       │   │   ├── Store.Identity.Persistence.Postgres/
│       │   │   ├── Store.Identity.Keycloak/
│       │   │   └── Store.Identity.Infrastructure/
│       │   └── Hosts/
│       │       ├── Store.Identity.Host.Api/
│       │       ├── Store.Identity.Host.Migrator/
│       │       ├── Store.Identity.Host.OutboxWorker/
│       │       └── Store.Identity.Host.KeycloakWorker/
│       └── tests/
│           ├── Store.Identity.Domain.Tests/
│           ├── Store.Identity.Application.Tests/
│           └── Store.Identity.Infrastructure.Tests/
├── tests/
├── observability/
└── loadtests/k6/
```

The platform libraries depend on contracts, never on service implementations.
Kernel.Domain supplies domain primitives. Kernel.Platform supplies handler contracts, transport mappings and delivery protocols.
Use Observability.Core for workers and jobs. The web package adds middleware and metrics endpoints.
Do not create unused hosts or adapters by copying this tree.

[Check the host reference graph](references/S01.cs.txt)


## Anti-Pattern

Adding every package to every project through shared build props.

## Verification

Add a forbidden host reference to a temporary fixture. Confirm that the
dependency check fails even if the service never resolves that type. Remove
the edge and repeat the build from an empty output directory.

Run dotnet build on the solution and inspect direct and transitive project references.
Run S56 from Infrastructure.Tests for each executable. Prove the API has no broker or admin client dependency.
Start each worker without the other worker's credentials. Run the migrator with a separate identity.
Compare the Docker targets, chart workloads and CI jobs against the actual host list.
