---
id: DO05
title: TLS Certificate Rotation
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [tls]
tier: production
maturity: theory-only
evidence: []
related: [DO06, KO05]
---
# TLS Certificate Rotation

## Scope

[N05 · Database and Infrastructure Operations](../navigation/N05-reading-map.md)

Replace a serving certificate while old and new
clients share a deployment.

### Related mechanisms

- [DO06 · Secret Rotation with Overlapping Credentials](DO06-secret-rotation-and-overlapping-credentials.md)
- [KO05 · Kubernetes Graceful Pod Termination](kubernetes/KO05-graceful-pod-termination.md)

## Normative Rules

- Inventory hostnames, trust stores and reload
  behavior.
- Validate the certificate chain and key pairing in
  protected tooling.
- Deploy overlapping trust before changing issuers.

## Boundary Constraints

Updating a mounted Secret does not guarantee
application reload.

A subPath mount does not receive automated updates.

Existing connections may retain the old session.

## Example

```sh
openssl s_client -connect api.example.invalid:443 \
  -servername api.example.invalid -verify_return_error \
  -verify_hostname api.example.invalid
```

Use a controlled endpoint and the intended trust
bundle.

Open fresh connections to each replica.

Compare peer serial numbers, names and expiry with the
rollout inventory.

### Decision table

| Observation | Action |
| --- | --- |
| Issuer unchanged | Check leaf and intermediate chain |
| New trust anchor required | Roll out trust before serving the new chain |

### Operational response

Stop promotion when a client fails validation.

Restore a still-valid trusted certificate if
necessary.

Retire the old issuer only after all dependent clients
migrate.

## Trade-offs

Overlapping trust enables gradual rollout but
temporarily expands accepted issuers.

Compromised keys require an incident response plan.

## Verification Signals

Test old and new clients during overlap.

Verify an untrusted chain fails and no replica serves
an expired certificate.

### Technical reference

[TLS Certificate Rotation — kubernetes.io](https://kubernetes.io/docs/concepts/configuration/secret/)

## Anti-Patterns

Disabling verification to make rotation appear
successful.
