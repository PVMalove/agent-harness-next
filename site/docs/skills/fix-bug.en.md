# Fix bug — Bug fix

## 1. Name and localization

- **English name:** `fix-bug`
- **Russian translation:**

```text
Исправление бага
```

## 2. Full translation of the skill text

<div class="ah-skill-text" markdown="1">

```yaml
name: fix-bug
description: Fixes a ticket labeled `type::bug` or `type::hotfix` through a bugfix batch of the backend orchestration: chooses the target from the label and `--target`, attaches the bug to its epic or creates `release/X.Y` after a confirmation, and drives the batch from diagnosis through the changelog stage to publish. Use explicitly for a labeled bug ticket in a project with backend-orchestration; not for features, and never to open or merge a PR.
disable-model-invocation: true
```

### Fix bug

Invoke only on an explicit request (`/fix-bug <ticket> [--target hotfix|hotfix=X.Y|integration=<branch>] [--qa full]`,
or `$fix-bug` in Codex). Read [`.harness/instructions/git-workflow.md`](../agents/git-workflow.md) §1–§2,
[`.harness/instructions/triage-labels.md`](../agents/triage-labels.md) and [`.harness/instructions/issue-tracker.md`](../agents/issue-tracker.md) first; if one
is missing, tell the user to run [`harness update`](../reference/cli.md) and stop.

`coordinator.py` below stands for `python .harness/orchestration/coordinator.py --repo .`. Every
tracker write goes through the tracker CLI with a body file, one publication command per shell call,
as `.harness/instructions/issue-tracker.md` defines. On GitLab, address the project as its
GitLab → Conventions section defines.

Never open a PR, never merge anything, never push to `base_branch`, `integration/*` or `release/*`,
and never create or move a tag. Steps 1 and 2 write nothing: every stop there happens before any
tracker, Git or ledger write.

#### 1. Check the opt-in

Run `coordinator.py dispatch status`. If the command is missing or refuses because the project did
not select [`backend-orchestration`](../backend-orchestration.md), stop before any write. Name the reason and offer
[`/fast-implement`](fast-implement.md), or enabling the `backend-orchestration` capability, as [`/implement`](implement.md) → Route
describes.

#### 2. Read the ticket

Fetch the ticket with the tracker CLI. It must carry exactly one of [`type::bug`](../reference/labels.md) and `type::hotfix`
and no other `type::*` label; otherwise stop before any write, name the labels found and the two
allowed ones.

Write the ticket snapshot to `.harness/.sandboxes/scratch/fix-bug-<ID>.json`:

```json
{"ticket": "#<ID>", "labels": ["..."], "body": "...", "parent": null,
 "epics": [{"ticket": "#<E>", "body": "...", "labels": ["status::specs"], "state": "open"}]}
```

`parent` is `{"ticket": "#<E>", "body": "..."}` of the parent epic, found by
`.harness/instructions/issue-tracker.md` → Child ticket, or `null`. `epics` lists every open ticket
with `status::specs`, each with its body, labels and state.

#### 3. Choose the target

Run `coordinator.py batch preflight --ticket '#<ID>' --kind bugfix --ticket-file <snapshot>`
with `--bugfix-target <value>` when `--target` was given, plus the usual estimates
(`--definition-of-done`, `--expected-file`, `--expected-changed-lines`). A stop is shown to the
human as is: two epics for one branch, an unreleased line, a bug without an epic and without
`--target integration=<branch>`, or a target against the epic of the bug. Never choose on
ambiguity.

The answer's `bugfix_target` names `target_ref`, the `label` change, the `epic`, the
`release_branch` with its `tag`, `confirmation_required` and the ordered `tracker_actions`.

#### 4. Confirm

When `confirmation_required` is not empty, ask the human one explicit question that names the
target, the label change (`target-override`), the epic the bug joins (`epic-attach`) and the release
branch with its tag (`release-branch-create`). Stop for the answer. On a no, stop: no batch is
created and nothing is written.

#### 5. Apply the confirmed actions

Only after the yes:

1. When `release_branch.exists` is false, run
   `coordinator.py batch release-branch --line X.Y --confirmed-by <human>`. It creates
   `release/X.Y` on the remote from the newest tag of the line and never moves an existing branch.
2. Apply `tracker_actions` in order through the tracker CLI: `replace-label` swaps the `type::*`
   label; `link-parent` makes the ticket a child of the epic by
   `.harness/instructions/issue-tracker.md` → Child ticket; `append-section` appends its `text` to
   the ticket body through a body file.
3. On any failure, stop without a batch. Fetch the ticket again, write a new snapshot and repeat
   step 3: the target must be the same and `tracker_actions` empty, or stop.

#### 6. Create the bugfix batch

Set `status::in-progress`, create the issue [worktree](../concepts/worktrees.md) as `/implement` does
(`.harness/skills/implement/references/issue-worktree.md`), then run
`coordinator.py batch create --kind bugfix --target <target_ref>` with `--qa-scope full` only for
`--qa full`, `--required-gate review --required-gate qa`, the ticket's `--allowed-path` values and
`--allowed-path <fragments_dir>/<ID>.md`.

#### 7. Drive the batch to publish

Drive the batch as `/implement` does (`.harness/skills/implement/references/workers.md`,
`commit-plan.md`, `error-stops.md` and `recovery.md`), with these differences:

1. Dispatch the `diagnostician`, then run `coordinator.py batch red-test --batch <id>`.
2. Confirm the cause: `coordinator.py batch auto-decide --batch <id> --ticket-rca-file <path>`, or a
   human [`batch decide --decision accept`](../guides/orchestration/decisions.md). A hotfix always needs the human.
3. Dispatch the developer, run `risk assess`, and always dispatch `code-review`.
4. At the stage `changelog`, write the entry by the "Changelog entries" rule of Technical Russian,
   ending with `(#<ID>)`, and run `coordinator.py batch changelog --batch <id> --entry-file <path>`.
   It commits the `patch`/`Fixed` fragment on top of the reviewed candidate; `CHANGELOG.md` and the
   version files never change. A stop on a changelog or version edit goes back to the developer by
   a human decision.
5. Run `risk assess` for the new candidate, then QA and publish.

#### 8. Finish

The route ends at the accepted publish. Offer [`/to-pull-requests <ID>`](to-pull-requests.md): it opens the PR into the
batch target after its own confirmation. Never open the PR here and never merge.

</div>

## 3. Contracts

- **Input (Input/Brief):** a ticket labeled `type::bug` or `type::hotfix` in a project with the
  `backend-orchestration` opt-in; optional `--target hotfix|hotfix=X.Y|integration=<branch>` and
  `--qa full`.
- **Output (Output/Report):** a [bugfix batch](../guides/fix-bug.md) with an accepted publish, the `patch`/`Fixed` changelog
  fragment in the candidate before QA, and after a confirmation the bug attached to its epic or a
  created `release/X.Y` branch; `/to-pull-requests` opens the PR.

## Source

[SKILL.md](https://github.com/PVMalove/agent-harness-next/blob/master/skills/first-party/engineering/fix-bug/SKILL.md)

## See also {#see-also}

- [The /fix-bug guide](../guides/fix-bug.md): the whole path of a bug and a hotfix, step by step.
- [/diagnosing-bugs](diagnosing-bugs.md): finding the cause of a bug and the RCA phase.
- [/release](release.md): assembling the changelog, the version, and the release PR.
- [/to-pull-requests](to-pull-requests.md): opening a PR and closing the ticket after the merge.
- [Clean-room QA](../guides/orchestration/qa.md): how the clean-room run, its scope, and its queue work.
