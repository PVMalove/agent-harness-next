---
id: S11
title: C# — Background Services
audience:
  - developer
  - code-review
languages:
  - csharp
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S11.cs.txt
    kind: code
implements:
  - A12
related:
  - C06
---
# C# — Background Services

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A12 · Messaging and Workflow](../architecture/A12-messaging-and-workflow.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [S10 · RabbitMQ Messaging](S10-messaging-rabbitmq.md)
- [S18 · Redis Streams with StackExchange.Redis](S18-redis-stackexchange.md)

A BackgroundService executes scoped jobs.

## Implementation Rules

1. Keep ExecuteAsync responsible for orchestration.
2. Create a scope for each batch and pass
   stoppingToken through waits and I/O.
3. Bound pending work before accepting another
   batch.

## Good Example

On shutdown stop fetching rows, await active tasks
within the host deadline and release claims that can
safely be retried.
An expired lease may allow another worker to resume.

[View C# example for S11](references/S11.cs.txt)

### Cancellation between claim and dispatch

#### Arrange

Start the worker against a test store with one pending
record.
Use a barrier in the outbound adapter so the test can
observe the claim before delivery finishes.

#### Exercise the boundary

Signal host shutdown while the adapter waits.
Allow the shutdown deadline to expire and start a
replacement worker against the same store.

#### Inspect the outcome

The first process stops accepting work.
The replacement can recover an unfinished claim after
expiry.
Compare the delivery key across attempts and verify
that completion is recorded only after the adapter
confirms success.

### A12 · Messaging and Workflow

When checkout depends on replies, persist the
expected phase before issuing the next command.
Save timeouts with a generation number so obsolete
timers cannot cancel a later phase.

Delay an authorization until after compensation.
Verify the owner reconciles the late result instead
of issuing a second capture.

### Review against A12

List each message with its owner, correlation key,
business key and terminal outcome.
Separate commands with a designated receiver from
events with zero or more subscribers.

Choreography limits coupling but makes long
compensations hard to trace.

### Regression check

Stop during a batch and verify the scope is disposed
and incomplete work can be reclaimed.

## Anti-Pattern

Injecting one scoped DbContext into a singleton
hosted service.

## Verification

Stop the host while idle and during a commit.
Check disposal and ensure cancellation never records
a successful delivery by itself.
