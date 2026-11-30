# Error stops

Read this when an error interrupts `/fast-implement`, before calling a human about it.

An **error stop** is any call to a human caused by an error: a hook block, an unexpected failure, or
a dead end with no analysed way forward. Ordinary questions are not error stops: an unclear
requirement, a choice of solution, or a planned confirmation gate (the seam, code review, commit and
push). A stop that `SKILL.md` prescribes without an error, such as a `hitl` ticket or an open
blocker, is not one either. This is the definition of the `diagnosing-bugs` skill's "RCA phase — on
an error stop"; if the two ever differ, that phase's definition applies.

## Before an error stop

Handle the error by its output:

1. **An `FMEA: <guid> (<title>)` line** (or a `fmea` field beside `reason_code` in a hook's JSON
   answer): apply the `recovery` of that catalog entry, which is the printed remedy
   (`harness fmea show <title|id>` prints the entry), and repeat the failed step. Make at most two
   such recovery attempts for the same error; the third occurrence is an error stop.
2. **No `FMEA:` line:** the error has no analysed recovery. Do not try its remedy: it is an error
   stop at once. A remedy without an `FMEA:` line is only a hint for the human and the RCA phase.
   Your own slip that the output names directly (a mistyped flag, command or path, a missing
   argument) is not a harness error: correct the call and continue.

## On an error stop

Call the human, keep the stopped work for the human's decision, and continue without waiting for
an answer:

1. Leave the stopped ticket's checkout untouched: its `status::*` label, its branch and its
   uncommitted changes stay as they are. Never commit, stash, reset or discard them.
2. Run the RCA phase of the `diagnosing-bugs` skill ("RCA phase — on an error stop"). It ends with
   `RCA draft: <path>; bug ticket: <link | none: <reason>>. Continue with the next free ticket.` The
   phase files the bug ticket, or comments on its duplicate, without asking.
3. Report the stopped ticket, the draft path and the bug ticket link in one line: this is the call
   to the human. Then take the next free ticket as `SKILL.md` → "Resolve the ticket" step 2 picks
   it from the stopped ticket's parent epic, and run it from `SKILL.md` → "Pre-flight" in a clean checkout. When the current checkout has
   uncommitted changes, open a new worktree for the next ticket by
   `.harness/instructions/worktrees.md`.
4. Stop and report the draft path and the reason when the stopped ticket has no parent epic, no
   ticket qualifies, or a new worktree cannot be created.

An error stop relaxes no other rule: commit and push still need the developer's explicit
permission, a PR still needs the developer's explicit confirmation, auto-merge stays forbidden, and
every other tracker write still waits for the developer's explicit "yes"; only the RCA phase's bug
ticket or duplicate comment is written without asking.
