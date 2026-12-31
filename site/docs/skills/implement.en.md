# Implement — Implementation

## 1. Name and localization

- **English name:** `Implement`
- **Russian translation:**

```text
Реализация
```

## 2. Full translation of the skill text

<div class="ah-skill-text" markdown="1">

```yaml
name: implement
description: Coordinates one afk ticket labeled pipeline::full through architect, developer, code-review, QA and publish dispatches, then offers /to-pull-requests. Use explicitly when the backend-orchestration capability is installed; use /fast-implement for pipeline::fast and /to-guide for hitl. Never writes the feature code itself.
disable-model-invocation: true
```

The core lives in `SKILL.md`, and conditional procedures live in `references/`: the Claude Code
runtime (`claude-code-runtime.md`), the full-route test author (`test-author.md`), the issue
[worktree](../concepts/worktrees.md) (`issue-worktree.md`), the commit plan
(`commit-plan.md`), the automatic path (`auto-path.md`), stops and recovery (`recovery.md`), and
waiting for and observing workers (`workers.md`). The translation below covers the whole text in
its former order.

### Implementation

**Objective:** take exactly one ticket through `architect → developer → code-review → qa → publish`,
or through the stages of the ticket's project flow ("Batch preparation" → Flow selection), then offer
[`/to-pull-requests`](to-pull-requests.md). This session **is** the coordinator: it creates and observes the dispatches, but
does not implement the ticket itself.

Language contract: agents communicate with each other and write free-text protocol/state evidence in
English. Every completion report addressed to this coordinator is in Russian and includes
`"report_language": "ru"`; preserve commands, paths, IDs, and quoted evidence verbatim.
Machine-read report values stay exact English enums: `outcome: completed | blocked | failed`,
check `result: pass | fail | not_run`, and `blockers.status` / `risks.status: none | present`.
Each blockers/risks field is a status/details object; translate only its description.
This binds the text this session writes, not only the text it reads: translate the ticket into
English before it reaches a batch or a worker prompt. `definition_of_done` and `prohibited_changes`
are rejected outright when they carry Cyrillic, and a worker prompt carrying the untranslated
ticket body is the same contract violation the coordinator cannot see.

#### Route

This is the opt-in [`backend-orchestration`](../backend-orchestration.md) route. Confirm that the installed coordinator is usable:

```bash
python .harness/orchestration/coordinator.py --repo . dispatch status
```

If the command is unavailable or does not read its state, stop. For a [`pipeline::fast`](../reference/labels.md) ticket,
offer [`/fast-implement`](fast-implement.md). For a `pipeline::full` ticket, explain that the route needs the
`backend-orchestration` capability, or that the developer may relabel the ticket `pipeline::fast`
on the tracker and run `/fast-implement`. A `ledger_busy` answer is not unavailability: another coordinator operation holds
the ledger lock, so repeat the command after its `retry_after_seconds`. Do not repair and do not
infer the opt-in capability. Take one ticket to a terminal batch state before starting the next.
The only exception is an [error stop](#error-stops).

Before any tracker write, confirm this session is rooted in the main checkout. For an existing
issue worktree, follow `references/issue-worktree.md` → Session write access for this runtime (Claude
Code: `EnterWorktree` with `path=<issue-worktree>`, then `ExitWorktree` with `action: keep`, no
coordinator command between them) and run `worktree check --worktree <issue-worktree>` inside the
session sandbox. Continue on
`"writable": true`. On refusal, report the affected path and the setup command for this runtime.
For a new issue worktree, verify `runtime status` lists `worktree.create` or that the session can
write `.git/worktrees`. Probe the report inbox before changing ticket status and check the new
checkout before creating the batch. See [Session write access](#issue-worktree).

If another batch holds the same unfinished ticket, branch, or worktree, or `concurrency_budget` is
exhausted, check `batch list --open`, the conflicting dispatch, and its decision packet. Tell the
developer which batch blocks the work and how to finish it in the normal order. If its worker can no
longer send a report, first run `batch auto-report`, [`batch decision-packet`](../guides/orchestration/decisions.md), `dispatch status`, and
`ledger validate`, and quote the `startup` assessment of this dispatch: the worker state, the failure
classification, and what remains unknown. Explain which option applies — waiting, fixing the start, a
human-approved [`batch resume-stop`](../guides/orchestration/recovery.md), `batch rewind`, or cancelling an unsent dispatch — and why the
others do not fit. Only after that, offer `batch abandon` as a separate explicit human decision about
the whole batch: show a copy-ready command with the actual batch ID, the verified operator name,
`--approved-at "$(date -u +%Y-%m-%dT%H:%M:%SZ)"`, and a reason based on the observed failure. Do not
substitute `--approved-by` as if the operator has already approved the action, and do not run the
command for the operator without that approval. `ledger clean` deletes only orphaned evidence, and
`ledger reset` does not clear an active batch.

#### Batch preparation

The coordinator takes every procedure from agent sources only: this skill,
`.harness/orchestration/playbook.md`, `.harness/orchestration/roles/`, the guides in `.harness/instructions/`,
and the `--help` and `remedy` output of the coordinator CLI. It does not take a procedure from a
Russian human document (`backend-orchestration.md`, `site/docs/`, `ARCHITECTURE.md`,
`site/docs/skills/`, `site/docs/hooks/`). It does not copy conventions from another batch and does
not read ledger files in `.harness/orchestration/state/`; it reads state only through CLI commands
(`batch list`, `batch decision-packet`, `dispatch status`). If these sources do not give a step, that
gap is a blocker: the coordinator stops, reports it to the developer, and does not reconstruct the
step.

Start these steps only after the ticket pre-flight in "The coordinator contract" (blockers,
`status::in-progress`). Read [`approval_policy`](../getting-started/settings/orchestration/policies.md) from [`.harness/orchestration.json`](../getting-started/settings/orchestration/index.md) first. Under
`approval_policy: auto`, read `references/auto-path.md` before step 5: it decides who runs
[`batch approve`](../guides/orchestration/run.md) and every later approval.

**Flow selection.** Choose the ticket's flow before step 1. Never guess it, and never edit the ticket
to record it. The flows file is `<repo>/.harness/flows.json`.

- **No flows file:** omit `--flow`. If the ticket names a flow other than `builtin-backend`, stop and
  report it.
- **The flows file exists:** read the ticket's `## Flow` section (the `**Flow:**` line on the local
  tracker). Then compare the ticket's paths with the writer roles in the stages of each flow: UI files
  fit a flow with `frontend-developer` when the project has one; other files fit a flow with a backend
  writer such as `developer`. Apply the first rule that matches:
  1. The ticket names more than one flow, no single flow fits all its paths, or the flow that rule 2
     or 3 gives does not fit them: stop and ask the developer. State the flow that the ticket names,
     if any. Offer [`/to-tickets`](to-tickets.md) to split a ticket with mixed paths.
  2. The ticket names one flow: use that flow.
  3. No name, and `default_flow` names a flow from `flows`: use `default_flow`.
  4. No name, and `default_flow` is `builtin-backend`: stop and ask the developer which flow applies.
- **Show the choice.** Run [`harness flows . --flow <name>`](../reference/cli.md); a failure is a blocker. Before
  `batch create`, show the developer the flow name, the reason for the choice (the ticket's field,
  `default_flow`, or the developer's answer) and the printed stages, under every `approval_policy`. If
  a flow from the flows file has no `qa` stage or no `purpose: publish` stage, say that
  [`integration prepare`](../guides/orchestration/publish.md) and `/to-pull-requests` refuse its result, and ask whether to continue.
- **Pass it.** Give `batch create` the chosen name in `--flow`; `batch preflight` takes no `--flow`. If
  `batch create --supersedes` refuses `--flow` because the source batch has no flow, show the refusal
  and omit `--flow`, as the remedy says.
- **Writer.** If a printed stage has the role `frontend-developer`, pass
  `--writer-role frontend-developer` to `batch preflight` and `batch create`. For `builtin-backend`,
  choose the owner as "The coordinator contract" describes.
- **Project flow.** For a flow from the flows file, the pinned graph replaces the fixed role order of
  this skill: follow the batch's `next_action`. Pass `--required-gate review` only when the graph has a
  review stage, and `--required-gate qa` only when it has a `qa` stage. At `next_action: flow-gate`,
  a `human-approval` stage always needs the developer's decision through `batch gate`. A `review-gate`
  stage is evaluated by `batch auto-decide` under `approval_policy: auto`; under any other policy,
  propose `batch review-gate` and run it only with the developer's `--approved-by` and
  `--approved-at`.
- **Red QA in a flow.** This rule also covers `builtin-backend`. Under `approval_policy: auto`,
  `batch auto-decide` returns the code to the writer itself if a code check failed and the writer
  stage has visits left; otherwise it pauses the batch. In every other case, read the `qa` report and
  propose the route for the cause. Each command that you propose needs the developer's approval. If
  the batch is paused, propose `batch resume-stop` before the `batch decide` command.
  - **The change causes the failure.** If the `qa` stage has a `changes_requested` transition, propose
    `batch decide --decision retry`: it returns the code to the writer. Without that transition,
    `retry` only repeats the `qa` stage: propose `batch decide --decision fail` if the `failed`
    transition leads to the writer stage, otherwise `batch rewind --to <writer stage>`.
  - **The environment causes the failure.** If the `qa` stage has a `changes_requested` transition, do
    not propose `retry`: it spends a writer visit. After the environment is repaired, propose
    `batch decide --decision block`, then `batch resume-stop`. A `qa` stage without a `blocked`
    transition then runs again on the same commit.
  - **The writer stage has no visits left.** Neither `retry` nor `batch rewind` returns the code to that
    stage. Propose `batch abandon` and a new batch.

1. **Integration ref.** Use the ticket's `## Integration Branch` value (the `**Integration branch:**`
   line on the local tracker). If the ticket has no such
   section, use its `## Git base` value. If it has neither, use the same section of the parent epic.
   A missing value for a ticket that has a parent epic is a blocker; do not infer it from the
   checkout or from memory. A ticket without a parent epic uses `base_branch`: omit
   `--integration-ref`.
2. **Issue worktree.** Create it before `batch create`. `batch create` refuses a worktree that
   `git worktree list` does not show. Use `worktree create` and the exact commands in
   `references/issue-worktree.md`. Confirm `"writable": true` from
   `worktree check` before `batch create`. If access is missing, follow Session write access for
   this runtime and repeat the check. Stay in the main checkout.
3. **Batch scope.** Run `batch preflight` with the same `--ticket`, `--definition-of-done`,
   `--allowed-path`, `--expected-*`, `--dependency` and `--writer-role` values as `batch create`;
   preflight takes no `--goal`, `--prohibited-change`, `--branch`, `--worktree`,
   `--integration-ref`, `--required-gate` or `--flow`. Translate the
   ticket into English first: `batch create` rejects Cyrillic in `--goal`, `--definition-of-done`,
   and `--prohibited-change`. Keep commands, paths, and IDs verbatim. Map the ticket sections:
   each `## Acceptance criteria` item → `--definition-of-done`, each `## Out of scope` item →
   `--prohibited-change`, each item of the parent epic's `## Non-Goals & Rejected Alternatives` →
   `--prohibited-change` when the ticket names `## Parent: #<epic>`, and the paths of `## Contract touchpoints` and
   `## Relevant Files (Discovery Context)` → `--allowed-path` and `--expected-file`.

   **Pipeline cost.** After a passing `batch preflight` and before `batch create`, compare the
   `pipeline::full` label with the ticket's actual size. Show the developer the estimate: the
   preflight's `expected_files` and `expected_changed_lines`, the ticket's `## Story Points`, and
   `story_points.fast_threshold` from [`.harness/project.json`](../getting-started/settings/project.md). If every expected file is
   documentation or skill text (`*.md`, `docs/**`, `site/**`, `skills/**`), or the Story Points are at
   or below `fast_threshold`, offer to relabel the ticket `pipeline::fast` on the tracker and run
   `/fast-implement` instead. The developer decides; wait for the answer under every
   `approval_policy`. Continue with step 4 unless the developer chooses `/fast-implement`; then stop
   before `batch create`. Never relabel the ticket yourself.
4. **Create the batch.** Repeat the list flags once for each value.

   ```bash
   python .harness/orchestration/coordinator.py --repo . batch create \
     --ticket "#<ID>" --branch "feature/issue-<ID>-<slug>" --worktree "<absolute worktree path>" \
     --integration-ref "<integration-branch>" --goal "<English goal>" \
     --definition-of-done "<English item>" --prohibited-change "<English item>" \
     --allowed-path "<path or glob>" --expected-file "<path>" --expected-service "<service>" \
     --expected-changed-lines <N> --required-gate review --required-gate qa \
     --flow "<flow>"
   ```

   Pass `--flow` only when Flow selection chose one.

   `--ticket`, `--branch`, `--worktree`, `--definition-of-done`, `--prohibited-change`, and at least
   one `--allowed-path` are mandatory. `--branch` must match `branch_pattern`. `--expected-file`,
   `--expected-service`, and `--expected-changed-lines` are mandatory when the project policy
   requires estimates. The CLI refuses an oversized ticket and prints a `remedy`.
5. **Approve the batch.** `batch approve` moves the batch from `planned` to `awaiting-approval`.
   The step depends on `approval_policy`:
   - `auto`: run `batch approve --batch <id>` yourself, without `--approved-by` and
     `--approved-at`; the policy records the approval (`references/auto-path.md`).
   - Every other policy: the step needs the operator's explicit approval. Show
     `batch approve --batch <id> --approved-by <operator> --approved-at <UTC time>`, as for
     `batch abandon`, and do not run it for the operator.

**Commit plan.** The architect puts its plan in the report field `commit_plan`. `report submit`
refuses a plan that breaks the rules below or names a path outside the batch `allowed_paths`; an
accept pins the reported plan. Pass a plan file only when the report carries none, and pin it with
`batch decide --batch <id> --decision accept --approved-by <operator> --approved-at <UTC time> --commit-plan-file <path>`.
The operator approves this decision; never supply `--approved-by` for them. A plan file passed beside
a reported plan must hold the same plan. Write the file under `.harness/.sandboxes/scratch/inbox/` or
the project session scratchpad `.harness/.sandboxes/scratch/sessions/<session_id>/scratchpad/`; a path
outside the repository and its worktrees, such as an external `/tmp` scratchpad, is refused. The file
is a JSON object with the single key `commit_plan`: a non-empty list in commit order.

```json
{"commit_plan": [{"id": "tests", "summary": "Add failing tests", "expected_paths": ["tests/**"], "covers": [1]}]}
```

Each entry has exactly these fields:

- `id`: unique; up to 64 characters of letters, digits, `.`, `_`, `-`; the first character is a
  letter or digit;
- `summary`: non-empty;
- `expected_paths`: a non-empty list of relative paths or globs, with no leading `/` and no `..`;
- `covers`: a non-empty list of 1-based `--definition-of-done` item numbers, without repeats.

Every definition-of-done item must appear in at least one entry. The CLI rejects a broken file and
prints the expected format.

#### The coordinator contract

Resolve the tracker ticket, the issue branch, and the blockers without opening a second batch for the
same work. The ticket status is part of this pre-flight: after the write-access probe in "Route",
before `batch create`, and before the issue branch is created. Check the ticket's blockers under any
current label. If any is still open, stop, name them, and make sure that `status::blocked` is set.
Otherwise replace the `status::*` label with `status::in-progress` exactly as pre-flight steps 1–2 of
`/fast-implement` do, and verify that it is the only `status::*` label. A failed label write is a
blocker, not a warning.

Before `batch create`, run the batch-level preflight with bounded expected files, services, and diff
size. Confirm the implementation owner from the ticket and the role manifests. For specialist work, pass
the same `--writer-role database-migrations` or `--writer-role messaging-integration` to
`batch preflight` and `batch create`. The default owner is `developer`. If compatible slices need
different owners, use dependent tickets. Pin the writer's explicit scope with `--allowed-path` (repeat
it; a path or glob inside the developer's write ceiling): batches with overlapping files run in parallel in their own worktrees,
and a change outside the scope is rejected. If the preflight rejects the ticket, stop and offer the
developer `/to-tickets` to split it. Never ask an architect to discover whether an oversized ticket should have been split.
When you call `batch create`, pass `--required-gate review --required-gate qa`: the full implement
pipeline explicitly sets both independent gates, the Standards/Spec review and the serialized
clean-room QA. For a project flow, pass only the gates that "Batch preparation" → Flow selection
names. Before the write-role (`developer`) dispatch, verify that these mandatory gates are
recorded in the batch's `required_gates`. If they are missing, stop early rather than send a worker
past a risk gate.

For each handoff, choose the worker checkout and pass its absolute path as `--worktree` to
`dispatch preflight`. Show `batch decision-packet`, then create an approved immutable brief. Pass the
same explicit `--worktree` to `dispatch send`; code-review also keeps `--checkout`. Preflight and send
verify the selected path, branch, and startup SHA. Start the worker in exactly `send.worker_worktree`
with a runtime mechanism that supports that existing directory. Verify that mechanism before launch:
`isolation: worktree` alone does not prove attachment to an existing worktree. If the runtime cannot
select that checkout, report a blocker.

The coordinator stays in the main checkout. The coordinator itself never does `cd` into a worktree,
not even as `cd <worktree> && …`: the shell working directory persists between commands, so one
`cd` moves the whole session. Read worktree files by absolute paths: `git -C <abs worktree> …`,
`rg <pattern> <abs worktree path>`, and the file-reading tools with absolute paths. If the session
has moved after all, `cd` back to the main checkout before the next command. A selected path is only
intent; the self-report proves the worker's actual working directory. Pass the brief's
`report_staging_path` to the worker verbatim: a role that has to guess where its report belongs
writes it outside the project.

**Claude Code runtime.** The Agent tool cannot select an existing checkout: a subagent starts in the
main checkout, and `EnterWorktree` refuses it there. Two paths exist; state which one the batch uses.

- `external` (strict): set the worker roles' `transport` to `external` in
  `.harness/orchestration.json` and send with
  `--adapter <main-repo>/.harness/adapters/claude_worker.py` (absolute path). `dispatch send` runs
  the adapter in `send.worker_worktree`, and the adapter runs a headless `claude -p` there with the
  brief's model, effort, and `allowed_tools`, so the worker's working directory is the issue
  worktree. Under the runtime (a brief with `execution`), the adapter waits for the worker in the
  foreground and exits with its code; without `execution`, it detaches the worker. The adapter
  builds the prompt. For a retry, put the retry lines in a file inside the repository and pass
  `--adapter-arg=--extra-prompt-file=<path>`. A permission layer may refuse launching an agent from
  the coordinator session. That refusal is a stop: show the developer the exact `dispatch send`
  command to run in their own terminal, then continue with `dispatch wait`.
- `in-process` (weaker evidence): the subagent's working directory is the main checkout, so the
  template's directory check would stop it. Replace that check in its prompt: it probes
  `git -C <worker_worktree>` for the top-level, branch, and HEAD, runs every command with `git -C` or
  `cd <worker_worktree> &&`, and uses absolute paths for every file. Its self-report then proves the
  checkout it works in, not its working directory; say so in the final report.
  - Skill profile: a Claude Code subagent inherits its parent's skill list (verified on Claude
    Code 2.1.332). An `in-process` subagent therefore sees the coordinator session's set: the main
    checkout's `interactive` profile, or all of `.harness/skills` when `interactive` is not set,
    plus the skills outside the project that the parent sees. The brief still pins `skill_profile`
    and `skill_profile_sha256` for that role, but neither the snapshot nor the `worker.roles` and
    `worker.default` profiles narrow the subagent's set. If a role must run with its own profile,
    use the `external` path for it. The external worker gets the narrowed set only when its
    adapter applies the brief snapshot.

**The test author in the full route** (`references/test-author.md`). The developer role owns the
route (preflight, executor, brief permission, log root, in-process launcher and refusals):
`.harness/orchestration/roles/references/developer-test-author.md`. The cycle is in
`../tdd/references/test-author.md`. The coordinator prepares only this:

- Install the project harness in the exact `send.worker_worktree` before dispatch, with
  `test_paths` and `test_runner` enabled there. Never copy the main checkout's runtime state or
  trust.
- Give the developer `Agent(test-author)` in `tool_policy.roles.developer`, or keep a project
  override that already allows it. Never widen the approved tools at launch.
- Point the worker prompt at the role file instead of restating the route. An unavailable author
  keeps the ordinary TDD and never creates a blocker or changes the Rust ledger.

`dispatch send` checks the adapter's flags against its `dispatch --help` before the handoff and
rejects an unsupported flag. Fix the `--adapter-arg` values and send the same approved dispatch once
more. Show the `limitation` from `adapter_preflight` in the send result when it is present. To
diagnose an app-server runtime without a worker, run `dispatch runtime-probe`; its result is
evidence, and the worker's model self-report stays mandatory.

The coordinator never writes feature code and never repairs state by hand. A report is evidence, not
the authority to advance. The architect precedes the developer; an accepted candidate passes the
required review, QA, and publish gates. A write-role worker that stopped before any change returns an
honest report with `outcome: blocked`, bound to the verified checkout commit, with empty
`changed_files` and no checks run. The coordinator decision packet returns an explicit recovery route
(`retry`, `block`, or a human-chosen `abandon`) without registering a candidate and without weakening
the validation of `completed` reports.

Before every write-role dispatch, the immutable brief carries an ordered commit plan. Each entry
names one independently reviewable logical change, its expected files, and the DoD items it covers;
use one entry only when the entire approved change is inseparable. The coordinator derives one entry
per DoD item; to use the architect's plan instead, pin it on the architect accept with
`batch decide --decision accept --commit-plan-file <path>`. A recovery keeps the accepted plan, or
replaces it with a newly approved plan that explains the changed boundary. The developer's completion
report maps every created commit to the entries it closes. A mapping that is not one-to-one needs
`dod_coverage` and `divergence_justification`. A report with a `not_covered` item can be accepted
only through `override-warning` with a note other than `none`, or returned with `retry`. A report
whose `changed_files` lie outside the brief's `write_paths` is recorded with a `scope_warnings` entry
and is accepted only the same way. Do not merge unrelated implementation, tests, documentation, or
type-only repairs into one recovery commit merely because they are staged together.

Follow the configured approval policy. Under `manual_all`, every transition needs explicit approval:
show the decision packet, ask, and wait. Under `low_risk`, the coordinator accepts a clean completed
report of a batch whose allowed paths lie inside `low_risk_paths` with an audited policy decision,
and the next eligible dispatch may already be approved. Under `milestone`, clean reports outside the
QA, publish, and risk milestones are also accepted automatically; stop at the remaining milestones.
Continue from the recorded `next_action` without asking the operator to repeat a policy decision.
Blockers, failed checks, risk triggers, review findings, and publish still require the applicable
manual decision. Never write `--approved-by` on the operator's behalf and never narrate a decision
the operator did not make. `human_approval_gate: tty` requires confirmation on the operator's
terminal for transitions that still need human approval. When you choose a recovery route for
`retry` or `abandon`, show the decision packet's `route_preview` (with the `--reason-category` or
`--retry-role` you intend to pass to `batch decide`) and follow the Recovery route table in
`.harness/orchestration/playbook.md` (situation → route → who approves → evidence). When a route
is `rebase` (`next_action: rebase`, also shown as `route_preview.accept`), create
`dispatch create --role rebaser`; after its accepted report, run the risk assessment and go to QA,
never to a new code-review. Report each
startup failure under its own classification (unsupported flag, missing or refused self-report,
capacity, rate-limit, service-unavailable) together with its recovery route.

When the runtime store holds a batch (attention `operational-hold`, or a refusal whose `REMEDY`
names recovery), run `recovery status --batch <id> --json`, fix the cause, resolve the open
attention, and run `recovery resume --batch <id>`. Recovery never reruns an accepted stage and never
starts a worker: continue with the `next` command it prints. An `ambiguous-effect` refusal waits for
a human decision. After a configuration edit, run `config validate --canonical --json` before the
next transition. Details: "Operational hold and recovery commands" in
`.harness/orchestration/playbook.md`.

Under `approval_policy: auto`, the coordinator makes each path decision by policy and writes it as
`policy:auto`; follow "Automatic path" in `.harness/orchestration/playbook.md`. Do not write
`--approved-by` or `--approved-at`: run `batch approve`, `dispatch create`, and a planned
`dispatch resume --trigger` without them. For every pending report that the `report submit` or
[`qa run`](../guides/orchestration/qa.md) chain did not accept, including the publish report, run `batch auto-decide --batch <id>`.
Before `batch auto-decide` on a developer report with a failed check, run the check in "A failed
check the diff may not cause" below. This is the one exception: when the evidence shows that the
diff does not cause the failure, do not run `batch auto-decide` and wait for the developer's
decision, a human approval under `auto`. The pipeline-cost question comes before `batch create`, so
it precedes the automatic path, which starts at `batch approve`. Pass only:

- `--commit-plan-file` with an exact copy of the architect's plan, only when the report carries no
  `commit_plan`;
- `--findings-file` for coordinator findings on a developer report;
- `--bug-ticket` after you file or reuse the tool's bug ticket through the tracker CLI;
- `--block-bypass --note` when a role worked around a block.

Pass nothing else, and never choose the decision yourself. After a refused command, run
`batch auto-report --batch <id>` to observe the evidence. This read-only command does not record a
stop. If it shows `observed_stop`, run `batch auto-decide --batch <id>` to record the pause, even
without a pending report, then show `batch auto-report` again. The automatic path ends at that
pause until a human recovery hands it back. Check `batch decision-packet`, `dispatch status`, and `ledger validate` before you
offer waiting, fixing the start, a human-approved `batch resume-stop`, or `batch rewind --to <gate>`
to repeat an earlier gate. If the infrastructure budget is exhausted, the batch stays paused until
such a human decision. Use the playbook's "Operator recovery" procedure. The original stop stays in
the history; all later approvals, including recognized 429 continuations, follow `manual_all`
unless the human's recovery command carries `--resume-auto`. When you present
`batch resume-stop` or `batch rewind` for the human to run, include `--resume-auto` unless the
human asked to keep the batch manual; then `batch auto-decide` continues the automatic path. Honor
an approval the human already gave explicitly in this session for the concrete operation; never
invent one, and never write `--approved-by` with a human's name for a step that human did not
approve.

When a stage's report is `blocked` only by an infrastructure failure although its work looks
complete (for example, the developer's commits match the plan), a human may decide
`batch decide --decision accept-conditional --infrastructure-failure --note <cause>`. The pipeline
advances as after `accept`, but the stage stays an open condition that a later code-review or qa
accept must close independently; publish refuses while one is open. Never choose this decision
yourself, and prefer `resume-stop` when the stage can simply be restarted.

A worker that bypassed a hook or tool block (with another form of the command, another tool, a
script file, `eval`, another interpreter, or a split command) violates the protocol: such a
report cannot be accepted or closed through an override warning, and the violation is recorded in `--note`. For
the architect and the developer (publish included), the decision is `retry` with the developer category (not `tooling`) or
`block`. For the read-only role code-review, qa, or verification, `--reason-category block-bypass`
is passed to `batch decision-packet` and, when its `route_preview.retry.route` equals `bypass-rerun`,
to `batch decide --decision retry`: the same stage repeats on the same SHA without a new candidate and
without spending a developer retry, and a new dispatch requires explicit approval under any `approval_policy`
except `auto`.

A report that instead
stopped with `tooling_blocker` is checked first, before its retry: its `command` is legal under the brief (allowed paths and
tool policy), and the `message` rejects it. If this is a false trigger, file or reuse a
bug ticket for the tool through the tracker CLI (tool, command, message, dispatch ID), name it
in `--note`, and run `batch decide --decision retry` when `route_preview.retry.route` equals
`tooling-retry`: the same stage repeats on the same SHA (the developer continues from its last
commit), and `retry_policy.max_developer_retries` is not spent. An illegal command is not a false
trigger: retry with the developer category that the evidence confirms. The
`tooling-retry-repeated` attention, raised by a third consecutive tooling retry on one candidate, is cleared only
after the tool is fixed.

**A failed check the diff may not cause.** When a developer report has a check with
`checks_run[].result: fail`, find out whether the diff causes the failure. Do it before
`batch auto-decide` under `approval_policy: auto`, and before you propose `retry` under any other
policy:

1. Name the failed tests from the check's evidence or its log.
2. List the candidate's diff: `git -C <abs issue worktree> diff --name-only <batch base>..<candidate>`.
   The failure is related when the diff changes a failed test file, a module that test imports, or
   the test configuration (`conftest.py`, `pyproject.toml`, `uv.lock`).
3. Run only the failed tests at the candidate from the coordinator session, without moving the
   session: use the command's own working-directory option, for example
   `env -C <abs issue worktree> <test command> <failed test ids>`. If they fail again, run them at the
   batch base in the same way.

Write the evidence in English as a findings file under `.harness/.sandboxes/scratch/inbox/`, in the
`--findings-file` format `{"findings": [{"summary", "files", "expected_evidence"}]}`: the failed
tests, the diff files, each run with its commit, result and duration, and the known differences of
the worker environment (for example, its sandbox). If the evidence shows that the diff causes the
failure, continue with `batch auto-decide` or the usual `retry`.

If the diff touches none of the failed tests and they pass alone or fail at the base too, a
developer retry cannot fix the code. No decision accepts that report: a failed check is a
`code_test` failure, so `accept-conditional` and `override-warning` refuse it, and every `retry` of
it is a developer-retry. Do not run `batch auto-decide` and do not propose `retry`: show the evidence
to the developer and wait for their choice:

- Fix the environment first (or the checks the brief carries), then
  `batch decide --decision retry --note <findings file and cause>`. The developer-retry reruns the
  checks without a code change and reports `outcome: blocked` with an empty `commit_map` and no
  failed check. For that report, propose `batch decide --decision retry --reason-category
  verification-infrastructure`: the route `verification` reruns the checks read-only on the same
  candidate. Or the developer decides `accept-conditional --infrastructure-failure --note <cause>`
  (above); after that accept, `batch carry-over --batch <id> --findings-file <path>` hands the
  evidence to code-review as a carried item.
- Or `block` the batch.

A defect found in a clean developer report whose DoD is met inside its allowed paths is no reason for a retry:
accept the report through `batch decide --findings-file <path>`, or after a policy auto-accept run
`batch carry-over --batch <id> --findings-file <path>` while the code-review dispatch is not created. The
finding goes into the code-review brief as a carried-over item (the `carry-over` route), and the single developer
retry is spent after the review. Retry a developer report without an accept only for an unmet DoD item
or a change outside the scope.

Each worker records a model self-report and is observed by the event-driven watchdog; these facts
serve as evidence and never give a reason to edit the immutable brief.

Use the brief's shared [Context Package](../guides/orchestration/context.md) ID across the architect, the developer, and resumed worker
sessions while the pinned base/candidate is unchanged. Before escalating, read only its starting
files and directly referenced symbols. A changed candidate creates one new shared package for its
review, not a duplicate per role. Continuations and retries stop at the project budget; a 429 is no
exception to that budget.

Run `dispatch wait` between send and report. `stale`, a model or worktree mismatch, a changed harness
snapshot, and a failed deterministic gate are blockers for the coordinator, not prompts for a broad
LLM recovery. Silence or a timeout does not prove that the worker stopped. Judge whether a worker is
alive only from `dispatch status --dispatch <id>`: `startup.worker_state`, `execution.state` for a
supervised worker, `heartbeat_at` and `stale`. Never use `ps`, `pgrep` or `kill -0` from the
coordinator session as evidence: the Claude Code sandbox runs each command in its own PID
namespace, so `ps -g <pgid>` is empty even for a live worker whose heartbeat still arrives.
`batch resume-stop`
refuses a worker whose `startup` state is `live` or `unknown`: stop it through its runtime and repeat
the command with `--runtime-stopped`. The `in-process` and external transports keep the same brief
and evidence contract.

A busy ledger (`ledger is locked by another operation`, or `ledger_busy` from `dispatch status`) is
transient: repeat `dispatch wait` or `dispatch status`. When a relayed `report submit` result carries
`completion`, the report is already recorded: never ask the worker to submit it again. Run its
`command` (`report complete --dispatch <dispatch-id>`) yourself and repeat it until no step fails; it
is idempotent. When the failed step needs a human, follow its remedy instead. Never remove the ledger
lock or any state file by hand. A lock that stays held goes to
`coordinator.py --repo . ledger release-lock`, which refuses a lock whose owner process is alive.
`ledger lock-status` shows the holder and the time left until a timeout release without taking the
lock. For the lock of a stopped sandboxed worker, show the operator a copy-ready
`ledger release-lock --force --approved-by <operator> --approved-at <time> --reason <why>`. It is the
operator's action, never yours, under every `approval_policy`.

In the runtime-store epoch, coordinators of different batches write in parallel and read from
snapshots. A `revision_conflict` on `generation` means that another command decided over every batch
first: repeat the command. The QA lane is a lease with a fencing token and a heartbeat
(`lease_ttl_seconds`). An expired lease of a dead owner (`owner-dead`) needs no `--force`: the next
`qa run` or a plain `ledger release-lock` reaps it. `[lease_held]` with `stale_heartbeat=true` means
that the owner may be alive (`owner-alive`, `owner-pid-reused`, `owner-in-other-environment`,
`owner-unknown`). Such a lease is never released automatically; only the operator's
`ledger release-lock --force` or `qa clear-stale-lease` clears it. `harness-runtime serve` must run
in a PID namespace that sees the coordinators.

Never start `harness-runtime serve` from your own Bash. In Claude Code, the `runtime-autostart` hook
starts it before the first coordinator command and releases it at the end of the turn; in
Codex and on Windows, the developer starts it. On a `[runtime-autostart-failed]` warning or a
`[runtime_unavailable]` refusal, stop the route and relay the cause, the remedy, and the journal path
(`<repo-id>.serve.log`) to the developer.

#### External launch and observation

Use the shipped example explicitly: `--adapter .harness/orchestration/adapters/claude_code.py`;
`claude` and `codex` are runtime executables, not adapters. Read the playbook's "Observable external
workers" section for its visible-console requirement, the explicit background choice, the native
access probe, and the per-invocation sandbox mode. A parent-side probe does not prove the worker
tool's sandbox access. Run the native worker probe before feature work; a permanent EROFS/EPERM needs
an environment repair.

Use `dispatch wait` for lifecycle signals. The console and `dispatch observe` read the existing events
locally: no extra model calls, agent progress prompts, or logs in the model context for observation.
For a supervised worker, `dispatch logs --dispatch <id> --follow` prints its run-log events as JSON
lines until the execution ends, without holding the ledger lock. An `in-process` worker has no event
stream (`stream_reason` says so); follow its self-report, heartbeat, and the `checkpoints` that
`observe` lists. A proven early exit takes the path auto-report → auto-decide → human
`resume-stop --restart`; the one confirmation covers only an unchanged successor and never resets the
infrastructure budget. A ready but unsent report takes the playbook's "Delivering a worker report
after a tool refusal" section, not another developer run. Keep the original file and check results
and the relay provenance.

An external worker whose brief pins `skill_profile` sees only the profile's skills. Its adapter checks
the SHA-256 of each `SKILL.md` in the main checkout against the snapshot and refuses the launch on a
mismatch; propose the dispatch again. The adapter then points the worktree links at
`.harness/.sandboxes/skill-sessions/<dispatch>/` with `skip-worktree` until the worker exits
(`issue-worktree.md` → Skill profile links). A brief with `rebase_target_commit` and the container
executor run without the profile. After a stopped runtime, `dispatch cancel --runtime-stopped`
restores the links.

#### Error stops

Before calling a human about an error, follow [`references/error-stops.md`](#error-stops): at most
two `FMEA:` recovery attempts, then on an error stop (at once for an error without `FMEA:`) the RCA
phase with its bug ticket and the next free ticket.

#### The worker prompt

Every worker prompt is this template, filled from the result of `dispatch send` and the CLI call
that sent it. The brief and the Context Package carry the task; the prompt also carries the mandatory
lifecycle. `<coordinator CLI>` is substituted with the Python executable, the absolute path of `coordinator.py`,
and the absolute `--repo` of the original dispatch (plus `--state-dir` when it is set). Paths are escaped for the
worker shell. The ledger address is preserved even when the worker runs in another worktree. The heartbeat interval is
copied verbatim from `dispatch send.heartbeat.every_seconds`.

```text
You are the <role> worker for dispatch <dispatch_id>.
Brief: <brief path from dispatch send>
Report staging path: <report_staging_path from dispatch send, verbatim>
Coordinator CLI: <coordinator CLI>
Expected worker checkout: <worker_worktree from dispatch send, canonical absolute path>
Expected startup SHA: <worker_snapshot_commit from dispatch send>
Before task work, run git rev-parse --show-toplevel, git branch --show-current and git rev-parse HEAD
in your runtime's current directory. Compare the top-level path and HEAD with the expected values
above, and the branch with the brief. Stop on any mismatch; do not reset Git history or claim
another checkout as your actual directory. Confirm your active model and the probed Git top-level:
<coordinator CLI> dispatch self-report --dispatch <dispatch_id> --model "<actual active model>" --worktree "<probed Git top-level>"
Proceed only after a successful self-report; escalate a mismatch or unavailable model identity.
Immediately after self-report and at least every <heartbeat.every_seconds> seconds while working, run:
<coordinator CLI> dispatch heartbeat --dispatch <dispatch_id>
Context Package <context_package_id>: start from its summary in the brief. Read only the indicated
start_line–end_line ranges needed for the task.
For more, read one section of the pinned package:
<coordinator CLI> context-package show --dispatch <dispatch_id> --section <section>
(for example related_tests, precedent_cards, memory or goal).
Work within the brief; escalate a blocker for anything the brief and the package leave out.
Before your final reply, write the completion report JSON to the exact report staging path using
the common and role-specific report contract, with report_language: ru.
Use exact English enums: outcome = completed | blocked | failed; checks_run[].result = pass | fail | not_run.
Set blockers and risks (also in every review axis) to {"status": "none", "details": ""} when absent,
or {"status": "present", "details": "<Russian description>"} when present. A none status requires empty
details; present requires a non-empty description. Put other explanations in output. Strings, translated
statuses, passed and not-run are invalid; no aliases or old report formats are accepted.
Then run:
<coordinator CLI> report submit --compact --file "<report_staging_path>"
Confirm the ledger receipt in one line. Relay any blocked transition or required next action.
If submission fails before recording, return the command and error as a blocker; keep the report file.
If the result includes completion, relay it to the coordinator for report complete; the report is
already recorded, so submit it only once. Chat text alone does not complete the dispatch.
```

An architect retry reads `retry_reason` from its immutable brief. The coordinator must record a
non-empty English `batch decide --note`; that note, the source dispatch, and the decision digest are
bound to the next transition. Historical or structured retries without a human note carry their
sealed routing rationale with an explicit source instead; never label it a human explanation. Do not
add an extra prompt file and do not read a sandbox-dependent TMPDIR. An explicit human retry with a
non-empty note acknowledges only that decision's unknown reason; other attention findings stay
independent.

A developer retry adds two lines from the `retry_start` of its `dispatch preflight`:

```text
Retry handoff: <retry_start.handoff, verbatim JSON>
Retry starting files: <paths from retry_start.starting_files>
```

This lifecycle is mandatory for every new or resumed worker session, including a developer retry.
A session that stopped at a checkpoint follows the separate checkpoint protocol instead of the completion
report. Final text without a recorded completion or a valid checkpoint is an unfinished
handoff; the coordinator requests the missing protocol from the same available worker session.

Large documents (the role catalog, `playbook.md`, `git-workflow.md`) and earlier reports reach the
worker only as section ranges of the Context Package or through the retry handoff. A developer brief
carries the accepted architect design in `accepted_design`; do not retell it in the prompt. The
prompt assigns exactly its own brief and, for a retry, the blocking findings from the handoff
(developer) or the retry reason line (architect).

A developer retry always starts a new session from the compact handoff and does not continue the history of the previous
developer session. The decision packet of the preflight carries `retry_context_estimate` and
`retry_context_warning` as evidence; they never block a dispatch. Code-review and QA stay new independent sessions; by the template
only their prompt changes. The handoff, the smart zone threshold, and the compact are defined in the
"Developer-retry handoff" section of the playbook.

#### Authoritative guidance

This is a short coordinator contract, not a second orchestration procedure. The full rules are
module-owned guidance:

- `.harness/orchestration/playbook.md` owns the lifecycle, the authority, the immutable brief, the completion
  evidence, the parallelism, and the metric rules.
- `.harness/orchestration/roles/` owns the boundary, the required proof, and the specialist trigger of each role.
- The `--help` output and the `remedy` of the coordinator CLI own the command syntax and the
  operational recovery.
- `.claude/rules/git-delivery.md` owns the mandatory branch, commit, merge, and PR-confirmation
  rules; `.harness/instructions/git-workflow.md` owns the issue-branch, push, and PR procedure.
- `references/issue-worktree.md` owns the issue worktree creation and its recovery.

Follow these files without duplicating or weakening their rules. Do not invent token metrics:
use only provider- or runtime-observed telemetry and keep the missing-data notes.

#### Completion

After an accepted publish, record the integration link before the merge or the deletion of the branch:
`python .harness/orchestration/coordinator.py --repo . integration prepare --ticket "#<ID>" --branch "<issue-branch>"`
(add `--batch <batch-id>` when several batches published the branch). The command writes only the
immutable integration record and is safe to repeat; on refusal, give its remedy to the developer and do not bypass it. Do not
edit a completed batch and its reports by hand.

If the batch's flow has a `pr-preparation` stage, run `batch pr-handoff --batch <id>` next. It verifies
that the developer's PR confirmation still covers the published candidate. Show the confirmed title,
description and target branch with the `/to-pull-requests` offer; on refusal, report its remedy.

Under `approval_policy: auto`, first show the final report of `batch auto-report --batch <id>`
(decisions, accepted risks, findings, retries, budget, DoD coverage, review and QA results).
Then offer `/to-pull-requests <ticket>`. Do not run it automatically,
do not open or merge a PR, do not write to the integration branch, and do not close the ticket with this skill. A pull
request needs the developer's explicit confirmation under every `approval_policy`; auto-merge is
prohibited. Leave
`status::in-progress` on the ticket: replacing it with `status::done`, closing the ticket and moving the unblocked dependents to `status::ready` is
done by `/to-pull-requests` after the merge.

</div>

### Coordinator issue worktree (`references/issue-worktree.md`) { #issue-worktree }

Read this before `batch create` and whenever this session needs write access to an existing issue worktree. It is the coordinator's procedure; workers prepare their checkout as [`.harness/instructions/worktrees.md`](../agents/worktrees.md) → Worker checkout environment describes, and the branch rules are in `.harness/instructions/git-workflow.md`.

A coordinator (`/implement`) must create the issue worktree before `batch create`. `batch create`
refuses a worktree that `git worktree list` does not show: `worktree '<path>' is not registered by git worktree`.
The coordinator runs these commands in the main checkout and does not work in the new worktree:

```bash
git fetch origin <integration-branch>
python .harness/orchestration/coordinator.py worktree create --repo . \
  --branch feature/issue-<ID>-<slug> --base origin/<integration-branch>
harness worktree-venv . .harness/.sandboxes/worktrees/issue-<ID>-<slug>
```

- On a GitHub tracker, first create the branch as a linked branch of the ticket, so every PR from it
  appears in the ticket's Development section: run `gh issue develop <ID> --name
  feature/issue-<ID>-<slug> --base <integration-branch>`, then `git fetch origin
  feature/issue-<ID>-<slug>`, and pass `--base origin/feature/issue-<ID>-<slug>` to `worktree create`.
  If `gh issue develop` refuses because the branch already exists, keep the branch, use the commands
  above, and tell the developer that the ticket is not linked to it.

- `worktree create` asks `harness-runtime` to run `git worktree add --no-track -b <branch> <path> <base>`. The runtime works outside the agent sandbox. The sandbox mounts `.git/worktrees` read-only, so the coordinator's own `git worktree add` stops half done there. The default path is `.harness/.sandboxes/worktrees/<last branch segment>`; the runtime refuses a path outside that directory. A repeated command answers `"created": false`. `worktree remove --path <worktree>` removes a clean managed worktree the same way and keeps its branch.
- If the runtime answers `protocol_unsupported` or `unknown_operation`, it is older than this command. Update and restart `harness-runtime`, or ask the developer to run `git worktree add --no-track -b feature/issue-<ID>-<slug> .harness/.sandboxes/worktrees/issue-<ID>-<slug> origin/<integration-branch>` in a terminal outside the sandbox.

- `<integration-branch>` is the ticket's `## Integration Branch` value. If the ticket has no such section, use its `## Git base` value, then the same section of its parent epic. For a task without an epic, use `base_branch` from `.harness/project.json`. If the value is absent for a ticket that has an epic, stop and report a blocker. Do not guess it.
- In a manual `git worktree add -b`, `--no-track` is required. Without it, the command writes the upstream of the new branch to `.git/config`. In a sandbox, `.git/config` can be write-protected. The command then stops half done: the branch exists, but the worktree does not.
- `git push -u origin feature/issue-<ID>-<slug>` (see [git-workflow.md](../agents/git-workflow.md#2-workflow-sequence), step 2) sets the upstream later. It writes `.git/config` too, so it can fail the same way in a sandbox. If it fails, push with `git push origin feature/issue-<ID>-<slug>` and tell the developer that the upstream is not set.
- `harness worktree-venv` makes the worktree's `.harness/.venv` a symlink to the main checkout's venv, so brief checks such as `make lint` run without `make bootstrap`. It links only when the worktree's `uv.lock` and `pyproject.toml` match the main checkout. Otherwise it answers `"status": "refused"` with the differing files and a remedy: a separate venv in the worktree (`UV_PROJECT_ENVIRONMENT=.harness/.venv uv sync --locked`). Do not run `make bootstrap` in a worktree with a linked venv: through the link it re-syncs the main checkout's venv. Run the command again after the recovery `git worktree add` below.
- Pass the absolute path of the worktree as `--worktree`, the branch as `--branch`, and the integration branch as `--integration-ref` to `batch create`. For a task without an epic, omit `--integration-ref`.

**Session write access.** Run the coordinator from the main checkout. After creating the
registered issue worktree, run the launch command from the operator's terminal.

```bash
python .harness/orchestration/coordinator.py --repo . worktree prepare \
  --runtime codex --worktree <issue-worktree> --launch
```

Use `--runtime claude` for Claude Code. Omit `--launch` to prepare the directories and print the
launch arguments. The command prepares shared coordinator state, report and brief staging, QA and
test runs, logs, and the npm and Playwright caches before startup.

- **Codex** applies the named permission profile to the parent session. It grants
  write access to the selected checkout, Git metadata needed for commits, and the prepared
  directories. On Linux, the default Codex network sandbox also blocks the Unix socket used by
  `harness-runtime`. To use the runtime from this session, add `--network-access enabled` if your
  policy permits it. This enables direct command networking when Codex has no active network proxy.
- **Claude Code** receives the shared directories as explicit write paths at launch: they stay
  writable while `EnterWorktree` moves the session into the worktree. The session calls `EnterWorktree`
  with the existing checkout's `path`, then immediately `ExitWorktree` with `action: keep`. The pair returns to the main checkout and keeps the worktree
  and its Git admin directory writable for this session. Run no coordinator command between the
  two calls. A new session repeats the pair. A subagent started with `isolation: worktree` cannot
  enter an existing worktree. In an existing Claude Code session, prepare the directories and call
  the same pair before working.

Run the write check through the coordinator session's shell tool inside its sandbox before dispatch.

```bash
python .harness/orchestration/coordinator.py --repo . worktree check \
  --worktree <issue-worktree>
```

Wait for `"writable": true`. The command probes the checkout, its Git admin directory, and shared
directories. Before reserving an in-process handoff, `dispatch send` repeats the checks for the
directories of the dispatched role and also probes worktree write access for write roles. Every
role requires the coordinator state, brief and report staging, and `runs/qa`; a developer also
requires `runs/tests`. A required path that is a symlink or not a directory refuses the start
(`required path is a symlink`). The logs, the caches, and runs a role does not require are optional:
a symlinked, non-directory, or unwritable one gets no write grant, a `warning: ... not granted`
line names it, and the work continues. On refusal, use the reported path to repair the session and
repeat the check.

**Commit through the runtime.** When the session can write the worktree but not its Git admin
directory, `batch create`, `dispatch preflight`, and `dispatch send` accept a write role if
`harness-runtime` answers with protocol 1.9 or later. The writer then commits with the coordinator
instead of `git add` and `git commit`:

```bash
python .harness/orchestration/coordinator.py --repo . worktree commit \
  --path <issue-worktree> --message "feat: <summary>" [--pathspec <path> ...]
```

The runtime stages every change of the worktree, or only the `--pathspec` paths read literally, and
commits on the worktree's branch with hooks off. Use `--message-file` for a long message; keep the
file outside the worktree, or it is committed too.

Rebase and merge go the same way:

```bash
python .harness/orchestration/coordinator.py --repo . worktree rebase --path <issue-worktree> \
  --onto <target> --upstream <old base>      # or --continue, --skip, --abort
python .harness/orchestration/coordinator.py --repo . worktree merge --path <issue-worktree> \
  --revision <commit> [--message "<title>"]  # or --continue, --abort
```

A conflict is an answer, not an error: `in_progress` is `true`, `conflicts` lists the unmerged
paths, and `git_output` holds what Git printed. Edit those files, then send `--continue`, which
stages every change of the worktree. A rebase never autostashes and never moves other branches; no
editor opens. `worktree commit` refuses while a rebase or merge is stopped. Each command refuses a
detached HEAD (a stopped rebase counts as its branch), the base branch, and an `integration/*`
branch before it asks the runtime. An interactive rebase still needs a writable Git admin
directory: open it with the session pair above.

**Skill profile links.** When an external worker's brief pins `skill_profile`, its adapter switches the worktree's `.claude/skills` and `.agents/skills` for the worker's lifetime. The adapter builds `.harness/.sandboxes/skill-sessions/<dispatch>/` in the main checkout and saves the original links in its `state.json`. It sets `skip-worktree` on a tracked link and points the link at that directory; it creates an absent link only where Git ignores the path. `git status` of the worktree stays clean, and the adapter restores the links when the worker exits. Do not repair a switched link by hand. After a stopped runtime or a crashed adapter, run `dispatch cancel --runtime-stopped` or recovery (`batch resume-stop`, `batch rewind`): both restore the links from `state.json`. `dispatch publish` refuses a batch commit that changes either link.

**Empty directory after `worktree remove`.** A session that opened write access to a worktree with the `EnterWorktree` `path` and `ExitWorktree` `keep` pair keeps its path in the sandbox configuration until the session ends. Before every command, the sandbox recreates an empty directory at that path as a mount point, so the directory comes back after `worktree remove`, even when git no longer lists the worktree. The sandbox also creates mask entries relative to the session's working directory: after a `cd` into `.harness/.sandboxes/worktrees/` or `.claude/worktrees/`, a `.claude/` directory with `.cc-writes` and empty `settings.json`-like files appears there. Neither is a worktree, and `git worktree prune` does not remove it. `harness health` names such directories apart and does not warn. `harness cleanup --mode hard` removes a directory that holds only directories and empty files; a directory that a live session still mounts stays, with the reason in `skipped`. Run the cleanup after that session ends. A repeated `worktree create` with the same path works over the empty directory.

**Auto-gc and a lost issue worktree.** `git commit` and `git fetch` start an auto-gc that expires the reflogs of every worktree; under the sandbox `.git/worktrees` is read-only, and the gc fails with `cannot lock ref 'worktrees/<name>/HEAD'` after a command that succeeded. The coordinator's git commands and the agent session (the `env` block of `.claude/settings.local.json`, which `harness update` adds when the file sets none of these variables) pass `gc.auto=0` through `GIT_CONFIG_COUNT`, so the gc does not start. Run `git gc` from a terminal outside the sandbox when the repository needs it. If git no longer lists the batch's issue worktree, `dispatch preflight` and the worker self-report refuse before the role works: the message says that the worktree is lost and whether its directory is missing or empty, and the remedy is `git worktree prune && git worktree add <path> <branch>` outside the sandbox, followed by the session write-access pair.

**Recovery after a partial failure.** A repeated `worktree create` recovers by itself while the branch still points to the base. For a manual command: if `git worktree add -b` fails and `git branch --list feature/issue-<ID>-<slug>` shows the branch, the branch exists and the worktree does not. Do not create the branch again and do not delete it. Run:

```bash
git worktree add .harness/.sandboxes/worktrees/issue-<ID>-<slug> feature/issue-<ID>-<slug>
```

Before this command, check that the branch points to the commit of `origin/<integration-branch>`: `git rev-parse feature/issue-<ID>-<slug> origin/<integration-branch>`. If the branch has other commits, stop and report a blocker. Then confirm the worktree with `git worktree list`.

Before launching a worker, pass the selected absolute checkout as `--worktree` to `dispatch
preflight` and `dispatch send`. For writers it must be the batch's registered issue worktree on
its issue branch at the immutable startup SHA. Code-review retains its explicit `--checkout`;
QA and publish use their own coordinator boundaries. Send verifies the choice again and returns
`worker_worktree` and `worker_snapshot_commit` for the launch prompt. The runtime must support
starting in that existing checkout; `isolation: worktree` alone does not prove that attachment.
In Claude Code the Agent tool cannot start a subagent in an existing checkout (it starts in the main
checkout and `EnterWorktree` refuses it there). For a worker whose CWD is the worktree, use the
`external` transport with `.harness/adapters/claude_worker.py`:
`dispatch send --adapter <main-repo>/.harness/adapters/claude_worker.py` runs it in `worker_worktree`
and it runs a headless `claude -p` there: in the foreground for the worker's whole run under the
runtime (a brief with `execution`), detached otherwise. An `in-process` subagent works through absolute
paths and `git -C <worker_worktree>`; its self-report proves the checkout it works in, not its CWD.
The worker probes and self-reports its actual canonical Git top-level, branch and HEAD. A main
checkout at the same SHA is still the wrong path for a writer. Keep the coordinator and its CLI
repo/state address in the main checkout. Never reset a candidate to satisfy a stale brief.

### Error stops (`references/error-stops.md`) { #error-stops }

Read this when an error interrupts the coordinator, before calling a human about it. The overall
picture is on the [Error stops and RCA](../concepts/error-stops.md) page.

An **error stop** is any call to a human caused by an error: a hook block, an unexpected failure, or
a dead end with no analysed way forward. Ordinary questions are not error stops: an unclear
requirement, a choice of solution, or a planned confirmation gate (an approval the
`approval_policy` requires, opening a PR). A stop that `SKILL.md` prescribes without an error, such
as an open blocker, is not one either, and neither is a recovery route of `recovery.md` or the
playbook that continues without a human. This is the definition of the `diagnosing-bugs` skill's
"RCA phase — on an error stop"; if the two ever differ, that phase's definition applies.

**Before an error stop**, handle the error by its output:

1. **An `FMEA: <guid> (<title>)` line**: apply the `recovery` of that
   [FMEA catalog](../concepts/fmea.md) entry, which is the printed remedy
   (`harness fmea show <title|id>` prints the entry), and repeat the failed step. Make at most two
   such recovery attempts for the same error; the third occurrence is an error stop. The
   source also provides for a `fmea` field beside `reason_code` in a hook's JSON answer, but hooks
   do not return it yet: their remedies stay hints. A worker dispatch is still retried only through
   the routes and budgets that `batch decision-packet` shows.
2. **No `FMEA:` line:** the error has no analysed recovery. Do not try its remedy: it is an error
   stop at once. A remedy without an `FMEA:` line is only a hint for the human and the RCA phase.
   Your own slip that the output names directly (a mistyped flag, command or path, a missing
   argument) is not a harness error: correct the call and continue.

**On an error stop**, call the human, keep the stopped work for the human's decision, and continue
without waiting for an answer:

1. Under `approval_policy: auto`, record the pause first (`auto-path.md`). Leave the paused batch
   and the stopped ticket's `status::*` label as they are: the human chooses the batch's route.
2. Run the RCA phase of the `diagnosing-bugs` skill ([RCA phase](diagnosing-bugs.md#rca)). It ends
   with
   `RCA draft: <path>; bug ticket: <link | none: <reason>>. Continue with the next free ticket.`
   The phase files the bug ticket, or comments on its duplicate, without asking.
3. Report the stopped ticket, its batch, the draft path and the bug ticket link in one line: this
   is the call to the human. Then take the next free ticket: run the frontier query of
   [`.harness/instructions/issue-tracker.md`](../agents/issue-tracker.md) → Wayfinding operations on the stopped ticket's parent
   epic and keep only `afk` + `pipeline::full` tickets: a `pipeline::fast` ticket goes through
   `/fast-implement`. The query's own order picks the first one. On GitHub or GitLab, claim it by
   that section's Claim operation. Start it from `SKILL.md` → "Route" with its own batch and issue
   worktree. The paused batch still counts toward
   `concurrency_budget`.
4. Stop and report the draft path and the reason when the stopped ticket has no parent epic, no
   ticket qualifies, the `concurrency_budget` is exhausted, or the coordinator itself is
   unavailable. With a `concurrency_budget` of 1 (the default), the paused batch exhausts it.

An error stop relaxes no other rule: a PR still needs the developer's explicit confirmation,
auto-merge stays forbidden, and every other tracker write still waits for the developer's explicit
"yes"; only the RCA phase's bug ticket or duplicate comment is written without asking.

## 3. Contracts

- **Input:** an AFK ticket, the installed opt-in capability, and the developer's explicit approvals.
- **Process:** the coordinator runs five handoffs, checks the model self-report and the liveness, and accepts
  only proven reports.
- **Output:** the accepted candidate SHA, the QA evidence, and an offer of `/to-pull-requests`.

## 4. Architecture diagram

![/implement: the pipeline with gates](../diagrams/previews/implement-pipeline.workflow.png)

## Recovery

`auto-report` observes, `auto-decide` records `paused`. A manual `resume-stop` and `rewind --to`
keep the original stop and enable `manual_all` for all following steps, including 429. With the
`--resume-auto` flag, they hand the batch back to the `auto` policy until the next stop, which
records a new `pause` event.
A human accepts a stage report that an infrastructure failure alone blocked after the work was finished with the
`accept-conditional` decision: the stage stays an open condition that a later independent gate
closes, and publish refuses until then. Without structural evidence, `resume-stop` proposes a cause
through a cautious heuristic over the blockers text; the human still decides.
Rewind does not change the Git history, but excludes the old dependent QA/review/risk from the active chain.
The counters are kept. Repeated developer work spends the retry budget; a restart after a
confirmed environment failure draws on a separate infrastructure budget.

Before send, the coordinator checks the explicit worker directory with `--worktree`, and the worker confirms the
actual path/branch/HEAD with the self-report. The coordinator CLI stays bound to the main repo/state.
The coordinator itself never does `cd` into a worktree, not even as `cd <worktree> && …`: the shell working directory
persists between commands, so one such call moves the whole session into the worktree. Worktree files
are read by absolute paths: `git -C <worktree> …`, `rg <pattern> <path in the worktree>`, and the file-reading
tools. If the session has moved after all, return it to the main checkout before the next
command.

When the runtime store holds a batch (attention `operational-hold`, or a refusal whose `REMEDY`
names recovery), run `recovery status --batch <id> --json`, fix the cause, resolve the open
attention, and run `recovery resume --batch <id>`. Recovery never reruns an accepted stage and never
starts a worker: continue with the command from the `next` field. An `ambiguous-effect` refusal waits
for a human decision. After a configuration edit, run `config validate --canonical --json` before
the next transition. The detailed limits are set by `.harness/orchestration/playbook.md`, section
Operator recovery.

### Worker startup failure

Silence, a timeout, or a missing report does not mean that the task has lost its purpose. Before
offering recovery or `batch abandon`, the coordinator runs the read-only commands
`batch auto-report`, `batch decision-packet`, `dispatch status`, and `ledger validate`.
`dispatch status` shows the `startup` assessment for each dispatch: the worker state (`absent`,
`reported`, `rejected-at-startup`, `stopped`, `live`, or `unknown`), the failure classification, and what
remains unknown. Capacity, rate-limit, and service-unavailable are classified separately from
code defects.

`dispatch send` validates the `--adapter-arg` flags against `dispatch --help` of the adapter before it passes the brief,
so an unsupported flag stops the send, and the dispatch stays approved and
unsent. `dispatch runtime-probe` checks the app-server runtime on an ephemeral read-only thread
without tools: the brief model in `model/list`, the `thread/start` fields, and the completion of one turn. A
capacity error after `thread/start` gives a classified failure, not READY. The probe writes nothing to the
ledger and does not replace the model self-report.

`batch resume-stop` restarts only a worker with a known outcome. If `startup` shows
`live` or `unknown`, the command refuses: the operator stops the worker through the runtime and repeats it
with the `--runtime-stopped` flag. For a rejected self-report, the previous contract does not change: a human
approval retires the dispatch, and the ledger rejects its late records. If the infrastructure
budget is exhausted, `resume-stop` refuses, and the batch stays paused until a human decision: wait,
fix the start, change the attention policy, run `rewind`, or decide on
`batch abandon` separately. `dispatch cancel`
cancels only an unsent dispatch, and `batch abandon` closes the whole batch; the brief, the report,
the Context Package, and the audit stay as evidence in both cases.

## Updating the launch and observation route

An example `.harness/orchestration/adapters/claude_code.py` ships, selected explicitly with
`--adapter`. The runtime executable is selected separately; the pack does not turn `codex` into an adapter.
The parent's access is checked and, before feature work, the worker's own tools. A global
sandbox shutdown is not required; an unsuitable profile is not repeated without preparing the environment.

The console reads the existing stream locally, without extra tokens and model messages.
The receipt, the process, the exit code, the ledger, and the handing over and acceptance of the report are shown separately. The first self-report
has its own deadline; only a proven outcome allows recovery. `resume-stop --restart`
allows one human confirmation to approve an unchanged successor. It keeps the operational budget,
and keeps manual_all unless the human passed `--resume-auto`. A ready source report can be passed through the standard report relay with an audit,
keeping fail/not_run. The architect-retry reason now comes from brief.retry_reason; the external
extra-prompt-file and the manual Retry reason line are no longer needed.

## Source

[SKILL.md](https://github.com/PVMalove/agent-harness-next/blob/master/skills/first-party/engineering/implement/SKILL.md)

## See also {#see-also}

- [The /implement guide](../guides/implement.md): how to run a ticket step by step and what to answer the coordinator.
- [The Coordinator role](coordinator.md): who accepts reports and runs the batch.
- [Enable and configure](../guides/orchestration/setup.md): how to install and enable `backend-orchestration`.
- [Policies](../getting-started/settings/orchestration/policies.md): the `approval_policy` modes, the retry limits, and the autopilot.
- [Recovery](../guides/orchestration/recovery.md): how to continue a batch after a stop or a failure.
- [/to-pull-requests](to-pull-requests.md): opening a PR and closing the ticket after the merge.
