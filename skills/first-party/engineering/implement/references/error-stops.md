# Error stops

Read this when an error interrupts the coordinator, before calling a human about it.

An **error stop** is any call to a human caused by an error: a hook block, an unexpected failure, or
a dead end with no analysed way forward. Ordinary questions are not error stops: an unclear
requirement, a choice of solution, or a planned confirmation gate (an approval the
`approval_policy` requires, opening a PR). A stop that `SKILL.md` prescribes without an error, such
as an open blocker, is not one either, and neither is a recovery route of `recovery.md` or the
playbook that continues without a human. This is the definition of the `diagnosing-bugs` skill's
"RCA phase — on an error stop"; if the two ever differ, that phase's definition applies.

## Before an error stop

Handle the error by its output:

1. **An `FMEA: <guid> (<title>)` line** (or a `fmea` field beside `reason_code` in a hook's JSON
   answer): apply the `recovery` of that catalog entry, which is the printed remedy
   (`harness fmea show <title|id>` prints the entry), and repeat the failed step. Make at most two
   such recovery attempts for the same error; the third occurrence is an error stop.
   A worker dispatch is still retried only through the routes and budgets that
   `batch decision-packet` shows.
2. **No `FMEA:` line:** the error has no analysed recovery. Do not try its remedy: it is an error
   stop at once. A remedy without an `FMEA:` line is only a hint for the human and the RCA phase.
   Your own slip that the output names directly (a mistyped flag, command or path, a missing
   argument) is not a harness error: correct the call and continue.

## On an error stop

Call the human, keep the stopped work for the human's decision, and continue without waiting for
an answer:

1. Under `approval_policy: auto`, record the pause first (`auto-path.md`). Leave the paused batch
   and the stopped ticket's `status::*` label as they are: the human chooses the batch's route.
2. Run the RCA phase of the `diagnosing-bugs` skill ("RCA phase — on an error stop"). It ends with
   `RCA draft: <path>; bug ticket: <link | none: <reason>>. Continue with the next free ticket.` The
   phase files the bug ticket, or comments on its duplicate, without asking.
3. Report the stopped ticket, its batch, the draft path and the bug ticket link in one line: this
   is the call to the human. Then take the next free ticket: run the frontier query of
   `.harness/instructions/issue-tracker.md` → Wayfinding operations on the stopped ticket's parent
   epic and keep only `afk` + `pipeline::full` tickets: a `pipeline::fast` ticket goes through
   `/fast-implement`. The query's own order picks the first one. On GitHub or GitLab, claim it by
   that section's Claim operation. Start it from `SKILL.md` → "Route" with its own batch and issue
   worktree. The paused batch still counts toward `concurrency_budget`.
4. Stop and report the draft path and the reason when the stopped ticket has no parent epic, no
   ticket qualifies, the `concurrency_budget` is exhausted, or the coordinator itself is
   unavailable. With a `concurrency_budget` of 1 (the default), the paused batch exhausts it.

An error stop relaxes no other rule: a PR still needs the developer's explicit confirmation,
auto-merge stays forbidden, and every other tracker write still waits for the developer's explicit
"yes"; only the RCA phase's bug ticket or duplicate comment is written without asking.
