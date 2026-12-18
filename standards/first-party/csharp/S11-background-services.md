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

### Late workflow reply

#### Arrange

Persist a pending operation and its deadline before
publishing the request.
Correlate the response with this operation.

#### Exercise the boundary

Deliver a timeout and then a success in reverse
processing order on two workers.
Serialize the state transitions.

#### Inspect the outcome

Read terminal state and emitted instructions
together.
A late reply may require reconciliation but cannot
silently repeat a completed step.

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
