---
id: A01-service-boundaries
title: Service Boundaries
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: core
maturity: theory-only
evidence: []
---
# Service Boundaries

## Scope

This standard applies to service interfaces, module contracts, and review decisions across the repository.
Architects and reviewers must enforce explicit service boundaries before approving cross-module integrations.
This document excludes language-specific validation syntax and transport tuning.

## Normative Rules

1. Each service must own its domain state and expose changes through an explicit contract.
2. Callers must validate untrusted input at the service boundary before passing data into domain logic.
3. A service must not read or mutate another service's private storage directly.
4. When a contract changes incompatibly, the owner must record the decision in a project ADR.

## Boundary Constraints

- External DTOs must stay separated from internal domain models at module boundaries.
- Cross-service calls must declare explicit timeouts and failure semantics.

## Trade-offs

- Explicit boundary mapping adds small translation layers, but it prevents storage coupling from leaking across services.

## Verification Signals

- The reviewer verifies that every cross-module dependency enters through a documented public interface.
- Boundary tests reject malformed external payloads before domain mutations occur.

## Anti-Patterns

- Sharing internal database tables across two services to avoid defining a contract.
- Passing raw request dictionaries directly into core domain functions.
