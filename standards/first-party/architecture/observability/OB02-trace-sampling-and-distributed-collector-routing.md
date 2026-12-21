---
id: OB02
title: Trace Sampling and Distributed Collector Routing
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: [opentelemetry]
tier: highload
maturity: theory-only
evidence: []
related:
  - A31
---
# Trace Sampling and Distributed Collector Routing

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [A31 · Distributed Tracing](../A31-distributed-tracing.md)
- [OB01 · OpenTelemetry Collector Backpressure and Loss](OB01-opentelemetry-collector-backpressure-and-loss.md)
- [OB04 · Latency Histograms and Fleet Percentiles](OB04-latency-histograms-and-fleet-percentiles.md)

A high-volume service cannot retain every trace.
Decide which traces are required for diagnosis, how much
sampling state fits in memory and where decisions occur.

## Normative Rules

- The tracing owner must define parent propagation,
  baseline selection and retention rules for errors and
  slow requests.
- When a stateful tail sampler needs a complete trace,
  route all spans for that trace to the same decision
  instance.
- Keep request totals and SLO indicators independent of
  selected traces.

## Boundary Constraints

Head sampling decides before the complete outcome is
known.
Tail sampling cannot reconstruct spans discarded
upstream.
A bounded decision window can exclude late spans.
Long asynchronous workflows may require separate traces
connected by links and durable operation IDs.

## Example

```text
arrival rate = 2000 new traces per second
decision wait = 10 seconds -> about 20000 active traces
mean retained size = 12 KiB per trace
payload estimate = about 234 MiB before overhead
```

Include span metadata, queues, duplicate arrivals and
uneven ownership in measured memory.
Test a slow dependency that increases spans per trace.
Distribute by trace identity before the stateful stage
and consider what happens when collector membership
changes.

### Failure exercise

Send identified fast successes, slow successes and errors
across two services.
Delay the final error span beyond the decision window.
Restart one decision instance while the trace is active
and observe partial traces.

### Recovery and acceptance

Measure late and missing spans by test ID.
Adjust routing stability, wait duration and memory
together.
Preserve a baseline of ordinary requests for comparison.
Roll back an expensive policy if collector pressure
causes broader signal loss.

| Condition | Choice |
| --- | --- |
| Early volume control | Head sampling |
| Decide after finding errors | Tail sampling |
| Tail decision across collectors | Route by trace ID |

## Trade-offs

Tail rules improve access to rare outcomes but require
buffering and consistent routing.
Head sampling costs less upstream.
Error-biased samples distort the observed fraction of
failures and cannot establish an unbiased service error
rate.

## Verification Signals

- Compare retained populations with independent counters.
- Trace one request across every hop and inspect parent
  links after a collector restart.
- Measure memory at peak trace arrival rate and during a
  burst of long spans.

### Technical reference

[Trace Sampling and Distributed Collector Routing — source documentation](https://opentelemetry.io/docs/concepts/sampling/)

## Anti-Patterns

- Estimating user-visible failure rates from
  error-selected traces.
- Sending spans round-robin to independent tail
  processors and assuming they reconstruct complete
  requests.
