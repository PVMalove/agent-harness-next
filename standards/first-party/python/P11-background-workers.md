---
id: P11
title: Python — Background Workers
audience:
  - developer
  - code-review
languages:
  - python
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P11.py.txt
    kind: code
implements:
  - A12
related:
  - C06
---
# Python — Background Workers

## Scope

A Python worker processes leased jobs outside the API process.

## Implementation Rules

1. Start the worker from its own hosts module.
2. Initialize only the queue, application and storage resources that
   role uses.
3. Stop new claims when termination starts.
4. Use bounded polls and propagate CancelledError after cleanup.
5. Close consumers before shared clients.

## Good Example

An outbox worker can finish completed rows under a bounded flush while
leaving the remaining lease to expire.
A worker that has not committed a message must not acknowledge it
during shutdown.

[View Python example for P11](references/P11.py.txt)

### Late workflow reply

#### Arrange

Persist a pending operation and its deadline before publishing the
request.
Correlate the response with this operation.

#### Exercise the boundary

Deliver a timeout and then a success in reverse processing order on
two workers.
Serialize the state transitions.

#### Inspect the outcome

Read terminal state and emitted instructions together.
A late reply may require reconciliation but cannot silently repeat a
completed step.

### A12 · Messaging and Workflow

When checkout depends on replies, persist the expected phase before
issuing the next command.
Save timeouts with a generation number so obsolete timers cannot
cancel a later phase.

Delay an authorization until after compensation.
Verify the owner reconciles the late result instead of issuing a
second capture.

### Review against A12

List each message with its owner, correlation key, business key and
terminal outcome.
Separate commands with a designated receiver from events with zero or
more subscribers.

Choreography limits coupling but makes long compensations hard to
trace.

### Regression check

Cancel during processing.
Check that the queue closes, the job remains recoverable and no
success marker is written.

## Anti-Pattern

Catching BaseException around the loop and retrying after
cancellation.

## Verification

Cancel during polling, external IO and completion separately.
Check no new claim is issued after stop, pending work is recoverable
and process shutdown respects the container deadline.
