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

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A12 · Messaging and Workflow](../architecture/A12-messaging-and-workflow.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [P10 · Messaging with aio-pika](P10-messaging-aio-pika.md)
- [P18 · Redis Streams with redis-py](P18-redis-py-asyncio.md)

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

### Cancellation during polling

#### Arrange

Start the event loop with a controlled async store and
a worker blocked in a cancellable wait.
Capture the current task list and the connection pool
checkout count.

#### Exercise the boundary

Request shutdown while the worker is idle.
Repeat with an item in flight and a suspended database
operation.
Await worker termination before closing shared
resources.

#### Inspect the outcome

Cancellation reaches the transaction cleanup path.
No task retains a checked-out connection after
shutdown.
An interrupted item remains eligible for redelivery and
the next process can distinguish it from completed
work.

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
