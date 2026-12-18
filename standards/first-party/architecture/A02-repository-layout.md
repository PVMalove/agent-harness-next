---
id: A02
title: Repository Layout
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A03]
---
# Repository Layout

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A03 · Layers and Dependency Rule](A03-layers-and-dependency-rule.md)

Several deployable units share a repository.

## Normative Rules

1. Place application code and its build entry point under backend/. Keep the
   solution or workspace, version policy and lock files at that level.
2. Put one deployable business capability under `backend/services/<service>/`. Keep
   its source, tests, container build, deployment manifests and CI definition
   together.
3. Place reusable contracts and platform adapters under backend/libs/. The library
   graph must build without importing a service project.
4. Keep tests that start several services under backend/tests/. Put workload
   scenarios in backend/loadtests/ and service-level dashboards in
   backend/observability/.
5. Use infra/ for the configuration of shared infrastructure. Use deploy/ for
   deployment groups and orchestration. Do not move an individual service's chart
   into a platform library.

## Boundary Constraints

Operations owns deployment manifests.
A shared library must not import a service.

## Example

Map responsibilities to existing directories before introducing a new top-level
folder.
The following layout shows a platform that uses Compose, Kubernetes and Jenkins.
Create only the deployment targets the project operates.

```text
.
├── README.md
├── Makefile
├── Jenkinsfile
├── deploy/
│   ├── docker/{groups,prod,scripts}/
│   ├── k8s/{namespaces,network-policies,groups,argocd,overlays}/
│   └── jenkins/{casc,dsl,pipelines}/
├── infra/                        # Collector, Prometheus, Loki, Tempo, identity provider
├── docs/{architecture,education,refactoring}/
├── site/
└── backend/
    ├── libs/
    ├── services/
    │   ├── Identity/
    │   │   ├── README.md
    │   │   ├── Dockerfile
    │   │   ├── ci/
    │   │   ├── helm/
    │   │   ├── k8s/
    │   │   ├── src/{Core,Infrastructure,Hosts}/
    │   │   └── tests/
    │   ├── Catalog/
    │   └── Order/
    ├── tests/
    ├── loadtests/k6/
    └── observability/
```

Use the language layout in S01 or P01 for each service.
The names above illustrate the .NET profile.
An extra API process, migrator or consumer does not create another business service.

### Introducing a new worker

#### Arrange

Locate the process that currently polls an outbox and the infrastructure component
that claims rows.

#### Exercise the boundary

Move scheduling and shutdown into a dedicated host.
Leave the claim protocol with the persistence adapter and remove the old
registration.

#### Inspect the outcome

Start the API without broker credentials.
Inspect the worker image for its own entry point and verify that the API no longer
polls.

## Trade-offs

Local duplication can cost less than a coordinated release of every client.

## Verification Signals

Build a single service with its declared libraries and without the source of
adjacent services.
Trace a release from the root build target to the service image, chart and
deployment group.
Reject a service-to-service project reference even if the solution builds.

## Anti-Patterns

Putting a service database model in a shared utilities package.
