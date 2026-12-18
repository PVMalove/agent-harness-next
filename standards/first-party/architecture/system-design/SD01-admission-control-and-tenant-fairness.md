---
id: SD01
title: Admission Control and Tenant Fairness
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
  - A55
---
# Admission Control and Tenant Fairness

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [T10 · Envoy Upstream Circuit Breaking and Pool Limits](../technologies/T10-envoy-upstream-circuit-breaking-and-pool-limits.md)
- [SD02 · Cascading Failure and Retry Amplification](SD02-cascading-failure-and-retry-amplification.md)

A shared service handles interactive requests and
expensive exports.
Protect completion of useful work during overload
even when the busiest tenant sends valid requests
within its nominal rate limit.

See [A55 · Bulkhead Isolation](../A55-bulkhead-isolation.md).

## Normative Rules

- The service must classify work using verified
  identity and measured resource cost.
- Admission must occur before acquiring a scarce
  downstream resource.
- Bound both active operations and queued work.
- The scheduler must expire queued requests that can
  no longer complete within their deadlines.

## Boundary Constraints

Per-instance rates multiply as replicas scale.
A tenant-wide guarantee needs an explicit allocation
across instances or a coordinated limiter.
Define behavior during coordinator loss.
A local fallback must stay inside a safe aggregate
budget at maximum replica count.

## Example

```text
database slots available to this role = 80
reserve for interactive work = 48
background ceiling = 32 concurrent one-slot jobs
four equal workers -> at most eight jobs per worker
```

Include surge replicas before assigning static
shares.
If an export opens two connections concurrently,
charge two slots or lower the job limit.
A requests-per-second quota alone cannot bound
occupancy when service time increases.

### Failure exercise

Drive two tenants with small queries and a third with
continuous exports.
Double the database service time without changing
arrival rate.
Observe which queues fill and whether unrelated
tenants still complete useful work.

### Recovery and acceptance

Reject excess exports early or defer them into a
bounded durable queue.
Return an explicit quota response for caller limits
and an availability response for service overload.
Resume gradually when wait time and free capacity
recover.

## Trade-offs

Hard reservations protect critical traffic but can
leave idle capacity.
Borrowing unused capacity improves utilization only
when borrowed work can release it soon enough.
Long nonpreemptible tasks need a separate limit.

## Verification Signals

- Measure accepted, rejected, expired and completed
  requests by workload class.
- Compare the least-served tenant with the overall
  rate using bounded cohorts.
- Verify that cancellation releases both permits and
  database connections.

### Technical reference

[Admission Control and Tenant Fairness — source documentation](https://sre.google/sre-book/handling-overload/)

## Anti-Patterns

- Giving every replica the entire database allowance.
- Queuing an unlimited number of operations behind a
  semaphore and reporting only active tasks.
