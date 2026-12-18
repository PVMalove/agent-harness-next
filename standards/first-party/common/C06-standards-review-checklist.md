---
id: C06
title: Standards Review Checklist
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
implements:
  - A03
  - A17
related:
  - C09
---
# Standards Review Checklist

## Scope

[N01 · System Design Reading Map](../architecture/navigation/N01-reading-map.md)

- [A03 · Layers and Dependency Rule](../architecture/A03-layers-and-dependency-rule.md)
- [A17 · Testing Strategy](../architecture/A17-testing-strategy.md)
- [C09 · Observability Checklist](C09-observability-checklist.md)

Use the Standards axis when reviewing a change to a service, worker or
shared library.

## Implementation Rules

1. Resolve the effective standard by ID, audience, language, tier and
   technologies.
2. Read the base and any active local extension or replacement.
3. Check the referenced ADR before treating an exception as intentional.
4. Flag theory-only guidance as unverified.
5. If no library is installed, cite the project's own applicable
   contract and state the gap.

## Good Example

For a checkout handler that opens a write transaction before fetching
prices, cite A09 and A40.
Point to the first remote call and the lock it holds.
Ask for a slow-provider test that measures active database transactions.

| Review area | Check on the changed path | Relevant rules |
| --- | --- | --- |
| Ownership | No sibling persistence access or web dependency in a worker | A03, C16 |
| Rejections | A timeout cannot appear as a missing item | A06, A07 |
| Delivery | ACK follows commit, partial completion cannot lose the suffix | A10, S19, P19 |
| Authorization | Actor comes from verified context, never a raw header | A14, A64 |
| Runtime | DI validation opens no sockets and observes changed settings | A13, A24 |
| Cache | Read bypass has a budget, session failure denies access | A39, A56 |
| Performance | No per-row remote requests or unbounded cleanup | A40, A66, A67 |
| Operations | No idle worker binding or mutable production tag | C14, C15 |
| Signals | No SQL payloads, raw paths or trace IDs in metric labels | C09, A30, A33 |

Only apply the rows relevant to the changed behavior.
Do not report a speculative defect solely because a technology is
absent.

### Changing the persistence provider

#### Arrange

List the public signatures reached from a command handler.
Include nested types in results and exceptions.

#### Exercise the boundary

Substitute a second store implementation in composition.
Check whether any handler now needs a provider import.

#### Inspect the outcome

Compile the application alone.
If a query exposes a provider expression, replace it with a named query
contract and test both adapters.

### A03 · Layers and Dependency Rule

A repository contract can belong to the domain when the aggregate owns
the abstraction.
Application-specific readers and integration ports belong to
Application.
Neither boundary may expose an ORM session, transport DTO or provider
exception as its protocol.
A host must not import a sibling host.
Use the host-neutral telemetry package for non-web processes.

Fail the build if a domain import reaches infrastructure, even through a
barrel module.

## Anti-Pattern

Blocking a change on personal preference without a rule, causal failure
or location.

## Verification

Record each finding with rule ID, changed location, trigger, observed
consequence and a focused verification step.
Distinguish a demonstrated violation from a missing proof.
Recheck affected signals with C09.
