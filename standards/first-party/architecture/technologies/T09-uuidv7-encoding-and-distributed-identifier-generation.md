---
id: T09
title: UUIDv7 Encoding and Distributed Identifier Generation
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: []
tier: highload
maturity: theory-only
evidence: []
related:
  - A68
---
# UUIDv7 Encoding and Distributed Identifier Generation

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [A58 · Sharding and Partitioning](../A58-sharding-and-partitioning.md)
- [SD05 · Idempotent Commands and Ambiguous Commit Results](../system-design/SD05-idempotent-commands-and-ambiguous-commit-results.md)

Choose UUIDv7 when decentralized creation and
approximate time locality are useful.
Treat uniqueness, chronological ordering and authority
to access an object as separate properties.

See [A68 · Distributed Systems Invariants](../A68-distributed-systems-invariants.md).

## Normative Rules

- The generator must encode the Unix timestamp in
  milliseconds and set the version and variant bits.
- Use a maintained implementation with a documented
  random source and clock rollback policy.
- The storage layer must enforce uniqueness.
- Specify canonical bytes for interchange and routing.

## Boundary Constraints

The high 48 bits carry time.
The remaining variable bits can include randomness and
monotonicity mechanisms defined by the generator.
Multiple producers in one millisecond do not provide a
globally ordered commit log.
A timestamp also exposes approximate creation time.

## Example

```text
bits 0..47   = Unix milliseconds, most significant byte first
bits 48..51  = 0111
bits 52..63  = rand_a
bits 64..65  = 10
bits 66..127 = rand_b
```

Use canonical text or explicitly agreed network-order
bytes on the wire.
Verify the database comparator and driver
representation with fixed vectors.
A platform GUID byte array can use a different order
from the canonical UUID representation.
Keep legacy routing vectors unchanged.

### Implementation details

Generate a burst with a fixed clock on several
processes.
Move one clock backward and restart the generator.
Observe whether it waits, maintains local order or
returns a valid but earlier value.
Check the behavior at the configured throughput
ceiling.

### Recovery procedure

Handle a uniqueness constraint violation explicitly.
A retry of the same business operation must preserve
its idempotency key.
Generate a replacement identity only after excluding
an already committed operation.
Use a durable revision for causality.

## Trade-offs

Time locality can reduce random index writes but can
concentrate new inserts on a hot range.
Random identifiers spread work differently.
An opaque public handle may be preferable when
creation time is sensitive.

## Verification Signals

- Round-trip byte and text vectors across languages
  and the database.
- Check the version and variant, ordering of distinct
  timestamps, duplicate count, index write latency and
  behavior during clock regressions.

### Technical reference

[UUIDv7 Encoding and Distributed Identifier Generation — source documentation](https://www.rfc-editor.org/rfc/rfc9562.html)

## Anti-Patterns

- Sorting distributed events by ID to infer causal
  order.
- Replacing an existing GUID hash input with canonical
  bytes without a routing migration.
