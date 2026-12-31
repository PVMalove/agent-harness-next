# Error stops and RCA

When the agent hits an error and cannot get back to work by itself, it does not wait for a human.
The agent writes the root cause to an RCA draft, files a bug ticket at once when the root cause is
in the harness, and takes the epic's next free ticket, so an automated run does not turn into a
manual one. The order applies to [`/implement`](../guides/implement.md) and
[`/fast-implement`](../guides/fast-implement.md).

## What an error stop is

An **error stop** is any call to a human caused by an error: a [hook](hooks.md) block, an unexpected failure,
or a dead end with no analysed way forward. Ordinary agent questions are not error stops: an unclear
requirement, a choice of solution, and planned confirmation gates such as the seam, opening a PR,
creating a ticket or a merge. Neither is a stop without an error that a skill prescribes, such as a
`hitl` ticket or an open blocker.

## The order before an error stop

The agent handles the error by its output:

1. **There is a `FMEA: <guid> (<title>)` line.** The error belongs to an analysed failure mode of
   the [FMEA catalog](fmea.md). In a hook's JSON answer, the `fmea` field plays the same role. The agent
   applies the entry's `recovery` and repeats the failed step. The agent makes at most two recovery
   attempts for the same error: the third occurrence of that error is an error stop.
2. **There is no `FMEA:` line.** The error has no analysed recovery, so it is an error stop at once.
   The agent does not try the remedy: without a `FMEA:` line it is only a hint for the human and
   the RCA phase. The agent's own slip that the output names directly (a mistyped flag, command or
   path, a missing argument) is not a harness error: the agent corrects the call and continues.

## What the agent does on an error stop

The agent calls the human but does not wait for an answer:

1. It leaves the stopped work as it is: the ticket's `status::*` label, the branch, uncommitted
   changes and the paused batch. The human decides what to do with them.
2. It runs the [RCA phase](../skills/diagnosing-bugs.md#rca) of the `diagnosing-bugs` skill: up to
   five "why" steps with evidence, the root cause and its class. The result is an RCA draft under
   `docs/tasks/rca-<symptom-slug>/`, which is never committed. It holds a proposed FMEA entry and,
   when the root cause is in the harness, a bug-ticket draft as well. The phase publishes that bug
   ticket to the tracker at once, without asking, or comments on the duplicate it found.
3. It reports the stopped ticket, the draft path and the bug ticket link in one line: this is the
   call to the human. Then it takes the epic's next free ticket by the frontier query.
   `/implement` takes only `afk` + `pipeline::full` tickets; `/fast-implement` takes `afk` +
   `pipeline::fast` tickets and opens a new worktree for the next ticket when the checkout is dirty.
4. It stops and reports the draft path and the reason when the ticket has no epic, no free ticket
   remains, or it cannot continue: for `/implement`, the `concurrency_budget` is exhausted (with the
   default of 1, the paused batch takes it) or the coordinator is unavailable; for
   `/fast-implement`, a worktree cannot be created.

Per-skill details are in the [`/implement`](../skills/implement.md#error-stops) and
[`/fast-implement`](../skills/fast-implement.md) sections.

## What stays with the human

An error stop lifts confirmation from one tracker write only, the RCA phase's bug ticket. Every
other confirmation rule holds:

- without a "yes", the RCA phase writes to the tracker only a new bug ticket labelled `type::bug`
  and `rca::done` or a comment on the duplicate. The agent picks the target tracker itself and
  fills the draft's decision section: `Published:` holds the link or the reason the publication
  failed. The agent does not retry a failed publication by hand; the draft stays for the human.
  Every other tracker write still waits for the developer's explicit "yes";
- only the human decides, later, whether the bug blocks the stopped ticket (`status::blocked` and
  a `Blocked by` line): the RCA phase never changes the stopped ticket's labels;
- before the bug ticket, the agent searches open `type::bug` tickets for the same root cause and,
  on a match, comments on the existing ticket instead of filing a new one;
- when the root cause is in the environment or a misuse, there is no ticket: the outcome is the
  draft with its proposed FMEA entry;
- commit and push in `/fast-implement` still wait for permission, a PR needs a separate
  confirmation, and only a human merges.

## How error stops become rarer

Every RCA ends with a proposed FMEA entry with a "do X and retry" scenario. The entry enters the
catalog together with an automated recovery test. After a [harness update](../guides/update.md) in the
project, the error prints a `FMEA:` line, so the next time the same failure is handled by step 1 of
the order above and no longer stops the agent.

<span id="next"></span>

## See also {#see-also}

- [FMEA catalog](fmea.md): how the entry that lets the agent recover by itself is built.
- [diagnosing-bugs](../skills/diagnosing-bugs.md): the full order of the RCA phase and the draft format.
- [Labels](../reference/labels.md): `status::*`, `rca::done` and `type::bug`, which this order mentions.
- [/fix-bug](../guides/fix-bug.md): the route that fixes the filed bug ticket.
- [Recovery](../guides/orchestration/recovery.md): what to do with the paused batch.
- [Troubleshooting](../guides/troubleshooting.md): typical failures that a human fixes.
