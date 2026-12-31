# diagnosing-bugs — Diagnosing errors

Source: [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/first-party/engineering/diagnosing-bugs/SKILL.md).
In `engineering-suite`, this first-party override keeps the upstream diagnosis loop. It differs from
upstream in these edits:

- it adds the [project memory](../concepts/memory.md) search step;
- it drops the call "Be aggressive. Be creative. Refuse to give up." from the feedback-loop phase;
- its description names the boundary with [`/tdd`](tdd.md): diagnosis finds the cause through a red feedback
  loop, and `/tdd` takes over once the cause is known;
- `SKILL.md` keeps the first way to build the loop, a failing test. The other ways in order and the
  branches for a flaky bug and a performance regression moved to
  [`references/feedback-loops.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/first-party/engineering/diagnosing-bugs/references/feedback-loops.md),
  which the agent reads when a failing test gives no red loop;
- the fix goes on the ticket's issue branch, per the Issue First rule in `.claude/rules/git-delivery.md`;
- it adds the [RCA phase](#rca) on an error stop;
- it adds the [section on the `diagnostician` role](#diagnostician) of a [bugfix batch](../guides/fix-bug.md).

After the symptom is pinned, before the hypotheses are ranked, an interactive session with memory
enabled runs `harness memory search . "<symptom, error, and module>"` once to search for past
fixes. Without an external CLI, it uses the installed entry point from the shared contract.
The pointers help propose a hypothesis; reproduction still proves the cause.
Disabled or unavailable memory leaves the ordinary diagnosis process.

The shared contract [`project-memory.md`](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/instructions/project-memory.md) distinguishes the search status
and the source status: `ok`/`stale_sources` allow the returned pointers to be considered;
`historical`, `unknown`, and unconfirmed sources require verification, and superseded sources are excluded.
A source is opened only when necessary, its hash is checked, and it is treated as untrusted
evidence. There is no automatic rebuild. In a dispatch, orchestration roles use the [Context Package](../guides/orchestration/context.md)
and escalate a lack of evidence to the coordinator, without calling the search.

## RCA phase — on an error stop { #rca }

The RCA phase finds the root cause of an [error stop](../concepts/error-stops.md), a call to a human
caused by an error, and writes it to a draft; it does not fix the error. When
the error carries a `FMEA: <guid> (<title>)` line, the agent first applies the recovery of that
[FMEA catalog](../concepts/fmea.md) entry, with at most two attempts, and enters the phase only if
the failure remains. An error without that line enters the phase at once.

The phase is a separate entry, not a step after Phases 1–6: it fixes nothing. The fix comes later,
through a bug ticket and `/tdd`. The phase follows
[`references/rca.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/first-party/engineering/diagnosing-bugs/references/rca.md),
and secrets are redacted in every evidence line and in the draft itself.

1. **Cause tree.** The agent builds a tree from the exact symptom down, at most five levels deep.
   At each level it lists every candidate cause, not only one, and gives each a status: `confirmed`
   or `refuted` with evidence (a command with its output, a log line, or a code line as
   `path:line`), or `open` with the next check that decides it. Only confirmed nodes are expanded;
   refuted ones stay leaves with their evidence, so the reader sees what was checked and what was
   not. A branch stops at the first cause that harness code, a harness contract or a harness process
   controls. A remedy or hint that misled or did not help is itself a harness defect. Without such a
   cause, the agent writes `Root cause: unresolved` with the last confirmed cause and must keep the
   open branches with their next checks.
2. **Root-cause class.** `harness` is code, a contract, a process, or a misleading remedy;
   `environment-or-misuse` is the environment (network, credentials, an external service, a machine
   state) or a use of the harness outside its contract. The class decides the draft: `harness` gets
   a bug-ticket draft, `environment-or-misuse` only the proposed FMEA entry.
3. **RCA draft.** The agent writes `docs/tasks/rca-<symptom-slug>/rca-<symptom-slug>.md`.
   `docs/tasks/` is gitignored, so the draft is never committed. It holds the stopped ticket, the
   symptom, the cause tree, the root cause and its class, the evidence, and a proposed FMEA entry
   with six keys and no GUID: only `python scripts/fmea_catalog.py new <title>` in the harness
   repository generates the GUID. `recovery` is written as an action and a retry ("do X and
   retry"). For the `harness` class, the draft also holds a bug-ticket draft labelled [`type::bug`](../reference/labels.md)
   and `rca::done`, whose body is the full RCA (symptom, reproduction, cause tree, root cause,
   evidence, fix direction, FMEA entry) rather than a summary, and a decision section the agent fills in: the target tracker,
   `Blocks stopped ticket: no`, and `Published:` with the ticket or comment link or the reason the
   publication failed.
4. **Duplicate search.** Before the bug-ticket draft, the agent searches open `type::bug` tickets
   for the same root cause or the same FMEA `title`, never the symptom alone. On a match, it drafts
   a comment to the existing ticket instead of a new one. When the search cannot run, the draft
   names the reason: the search is never skipped silently.
5. **Publication without asking.** The phase publishes a `harness` draft at once, without asking
   for a "yes": an error stop already calls the human, and the bug ticket is how the stop reaches
   them. The tracker gets a new ticket labelled `type::bug` and `rca::done`, or a comment to the
   duplicate. The agent records the link, or the reason the publication failed, in `Published:`; it
   does not retry a failed publication by hand, and the draft stays for the human. The labels
   `type::bug` and `rca::done` must already exist in the tracker, otherwise [`/setup-labels`](setup-labels.md) runs
   first. When the root cause is in the harness but the stopped work ran in a target project, the
   agent picks the harness tracker. The phase never changes the stopped ticket's labels: only the
   human decides, later, whether the bug blocks it. If it does, that ticket gets `status::blocked`
   and a `Blocked by #<bug>` line, plus the native dependency link on GitHub. An
   `environment-or-misuse` draft has nothing to publish: its outcome is the FMEA entry.

The phase ends with the line
`RCA draft: <path>; bug ticket: <link | none: <reason>>. Continue with the next free ticket.` and
never selects the next ticket itself: the calling skill ([`/implement`](implement.md), [`/fast-implement`](fast-implement.md)) does.
When a human invoked `diagnosing-bugs` directly, the agent reports the draft path and stops.

## The diagnostician role in a bugfix batch { #diagnostician }

A bugfix batch ([`batch create --kind bugfix`](../guides/orchestration/run.md)) has no architect: the `diagnostician` role works first.
When the ticket has the `rca::done` label, the diagnostician carries over the cause tree and the "Root cause"
section of the ticket and does not repeat the diagnosis; it reports the cause with `source: ticket-rca` as a
verbatim copy of the section. Without the label, the diagnostician goes through Phases 1–4, writes only the
failing regression test from Phase 5, and does not apply a fix; it reports the cause with
`source: diagnosed`.

The diagnostician commits the test only in the project's `test_paths` and reports it as `red_test`. The
coordinator runs the test with `batch red-test` in a clean checkout of the commit with the test, where the
production code equals the batch base, and accepts the report only when the test fails. Phase 6 and the fix
stay with the developer after the `confirm-cause` decision. The RCA phase on an error stop does not change.

`mattpocock-suite` continues to ship the unchanged
[vendor snapshot](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/diagnosing-bugs/SKILL.md).

## See also {#see-also}

- [Error stop and RCA](../concepts/error-stops.md): when an agent stops and calls a human.
- [FMEA catalog](../concepts/fmea.md): known failures and their recovery actions.
- [/fix-bug](fix-bug.md): fixing a bug or a hotfix through a bugfix batch.
- [/tdd](tdd.md): the test rules and the red → green → refactor cycle.
- [Project memory](../concepts/memory.md): what the memory holds and why it does not replace the source.
