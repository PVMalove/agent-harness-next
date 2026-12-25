---
id: DO06
title: Secret Rotation with Overlapping Credentials
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: []
tier: production
maturity: theory-only
evidence: []
related: [DO03, DO05]
---
# Secret Rotation with Overlapping Credentials

## Scope

[N05 · Database and Infrastructure Operations](../navigation/N05-reading-map.md)

Rotate a service credential without interrupting
long-lived connection pools.

### Related mechanisms

- [DO03 · Kubernetes Rolling Capacity and Rollback](DO03-kubernetes-rolling-capacity-and-rollback.md)
- [DO05 · TLS Certificate Rotation](DO05-tls-certificate-rotation.md)

## Normative Rules

- Confirm the provider supports overlapping
  credentials.
- Issue the successor with equivalent minimum
  privileges.
- Move consumers in stages and retire the old
  identity.

## Boundary Constraints

Existing authenticated sessions can outlive a
credential change.

A successful health probe on a pooled connection
does not prove fresh authentication.

## Example

```text
phase 1: issuer accepts A and B
phase 2: clients reconnect with B
phase 3: issuer rejects A
```

Create an independent test role B.

Force one canary to establish a fresh
connection.

Exercise permitted and forbidden operations
before recycling remaining pools.

### Decision table

| Observation | Action |
| --- | --- |
| New login works on every host | Schedule old credential retirement |
| Only warm pools succeed | Repair fresh authentication first |

### Operational response

Inspect authentication failures by credential
version without logging secret values.

If B fails, suspend retirement and restore a
valid client configuration.

## Trade-offs

Overlap provides rollback time but increases the
number of valid credentials.

Limit its duration and audit use of both
identities.

## Verification Signals

After revocation confirm a new connection with A
fails.

Check all workers, migrations and scheduled jobs
can start with B.

### Technical reference

[Secret Rotation with Overlapping Credentials — docs.aws.amazon.com](https://docs.aws.amazon.com/secretsmanager/latest/userguide/rotation-strategy.html)

## Anti-Patterns

Revoking the previous version after checking
only the primary web process.
