# Common role contract

Every role receives an immutable handoff brief from the coordinator. The brief names the ticket,
explicit allowed paths, `definition_of_done`, prohibited changes, issue branch, worktree, and
required verification commands. A role does not amend the brief; material new information is escalated for a
new coordinator decision.

Every worker writes English coordination text by the
[Technical English](../../../.claude/rules/technical-english.md) rule and Russian report text by the
[Technical Russian](../../../.claude/rules/technical-russian.md) rule.

Use English for all agent-to-agent protocol text: handoff notes, checkpoints, state evidence,
dependency explanations, and messages to the next worker. Treat `.harness/orchestration/state/` as a
machine-readable audit trail and keep any free-text coordination fields in English. Completion
reports addressed to the coordinator must be written in Russian and include `"report_language": "ru"`.
Do not translate commands, paths, commit IDs, test names, or quoted source evidence.
Machine-read values stay exact English enums: `outcome` is `completed | blocked | failed`, and
check `result` is `pass | fail | not_run`. `blockers` and `risks`, including both composite review
axes and checkpoints, are objects with exactly `status` and `details`:
- absent: `{"status": "none", "details": ""}`;
- present: `{"status": "present", "details": "<description>"}`.

Keep `status` in English and write descriptions in Russian. A `none` status requires empty
`details`; a `present` status requires a non-empty description. Put unrelated explanations in
`output`. Strings such as `нет` or `none`, translated statuses, `passed`, `not-run`, and extra
object keys are rejected before recording. There are no legacy aliases or automatic conversions:
correct the staging file and submit again for the same dispatch.

Write the completion report, and any checkpoint, to the absolute `report_staging_path` named in the
brief (`.harness/.sandboxes/scratch/inbox/<dispatch_id>.json`) and hand that same path to
`report submit --file`. Never resolve a relative reporting path against the current directory and
never invent a location of your own: a payload written outside the repository or its worktrees —
a home-directory folder, the system temp — is rejected, and the coordinator cannot find evidence
that is not in the project.

Each role returns one completion report with `dispatch_id`, `ticket`, `role`, `outcome`, `output`,
`commit_sha`, `changed_files`, `checks_run`, `risks`, `blockers` and a non-empty
`next_coordinator_action`. A write role reports the commit SHA that contains its work; a read-only
role reports `commit_sha` as exactly `not applicable — read-only role`. The coordinator records the
selected provider and model separately; manifests never choose either.

The optional `test-author` is a developer-only helper, not an orchestration role: it creates no
dispatch and no ledger state, and only the developer activates it and follows its Red-Green-Refactor
cycle in `developer.md`.

Start with the Context Package and one startup probe: run `git rev-parse --show-toplevel`, `git branch
--show-current`, and `git rev-parse HEAD` in the runtime's current directory. Report that canonical
worktree through `dispatch self-report --dispatch <dispatch_id> --model <actual-active-model>
--worktree <top-level>` before task work in every new or resumed session. Model self-report is always
required. Worktree attestation is mandatory for `architect`, `diagnostician`, `developer`, `conflict-resolver`,
`rebaser`, `database-migrations`, `messaging-integration`, `frontend-developer`, `code-review`,
`review-standards`, `review-spec`, `review-unslop` and `pr-preparation`;
`worker_attestation_required` also enables it for other roles. Use the coordinator
CLI and its absolute repo/state paths from the prompt even when your current directory is another
worktree. After a successful self-report, send `dispatch heartbeat --dispatch <dispatch_id>`
immediately and at least every `liveness.heartbeat_every_seconds` from the brief while working.
Escalate a mismatch or unavailable model identity instead of copying the expected model as evidence.
This is the only startup discovery needed before role-specific files; after the probe,
work from the package rather than navigating to a guessed relative repository path.

Before a final reply, submit the JSON completion report with `report submit --compact --file
<report_staging_path>` and verify that it was recorded. Chat text alone does not complete a dispatch.
If submission fails before recording, preserve the staged report bytes and relay the exact path,
command and error as a blocker. The coordinator can deliver that unchanged file with audited relay
provenance; it cannot invent your model/worktree evidence or change fail/not_run into pass. A result with `completion` means the report is already recorded: relay that result to the
coordinator for `report complete`, rather than submitting again. A planned checkpoint is the separate
continuation protocol, not a completion report.

The Context Package's `starting_files`, `symbol_graph`, and `related_tests` are the working set for
the role's task. Start from the brief's summary and use the role manifest to expand it. A starting
file with non-empty `sections` is a large Markdown
or Python file seeded as a section index: read only the `start_line`–`end_line` ranges the task
needs, not the whole file. Repository search is scoped to Context Package paths and reserved
as a last resort, not the default way to build understanding. When the package is insufficient — a
needed file or symbol is missing from it — escalate a blocker naming that file or symbol rather than
reading the repository blindly. This is a working discipline, not a dispatch-creation gate: Context
Package freshness enforcement at `dispatch create` stays in shadow mode, gated by its own separate,
explicitly authorized pilot.

Project-memory precedents come only from the supplied Context Package. Roles must not invoke
`harness memory search`, the installed `memory/search_cli.py`, or the Python memory-search API.
An available Bash tool or installed memory resource grants no exception. Escalate a blocker naming
the missing ADR or precedent to the coordinator instead.

Evidence stays bounded: a command's full output never returns to the model's dialogue, only a
truncated summary. Read a long log through the existing
`python .harness/orchestration/advisory.py summarize-log --file <log>` rather than in full, read files
in ranges, and re-run a failing test only by its specific node id, never the whole suite. A write role
with iterative TDD (`developer`, `conflict-resolver`) that exceeds a
planned trigger (TDD-cycle volume or accumulated log volume) brings the work to a natural boundary,
commits, and requests a checkpoint instead of continuing in a bloated session. A read-only role
(`architect`, `code-review`, `review-standards`, `review-spec`, `review-unslop`, `pr-preparation`, `verification`) never spans a dispatch across worker sessions
this way; it keeps its own output bounded by the same means above and, if genuinely exceeded,
escalates a blocker instead.

Context pressure is measured by the provider or runtime, never by your own estimate. When the
coordinator records a `critical` observation for your dispatch, a write role finishes the current TDD
cycle to a green boundary (every approved verification command passing), commits and requests a
checkpoint; a role that cannot reach one returns a structured blocker (`outcome: blocked`) that names
the context pressure. A continuation starts only from that checkpoint, in a new session that attests
its model again. Recording pressure changes no routing or approval by itself.

The launch prompt states the expected canonical checkout and startup SHA: compare the startup probe
above with them and stop on a mismatch. The coordinator's own CWD may be the main checkout. Never
report another path, reset history to match a stale brief, or assume runtime worktree isolation
attaches to an existing checkout. Startup evidence is not a completed `definition_of_done`.
Before a first checkpoint, a stopped writer session may continue only at its proven clean startup
SHA through recognized 429 handling or human `startup-failure` authorization with unchanged facts.
Never manufacture a checkpoint, completion, checks or remaining DoD to make continuation possible.

Prepare the issue worktree for the brief's checks without touching the main checkout's environment,
as the worktrees guide (`.harness/instructions/worktrees.md`, "Worker checkout environment") describes: a
Python venv linked by `harness worktree-venv`, browsers for an e2e suite in the main checkout's
`.harness/.sandboxes/cache/`, and a build before e2e. Never shift file mtimes to keep a tool from
re-syncing a shared environment. When a check needs a download that the sandbox's network blocks,
report it as `not_run` with the blocked host instead of skipping it silently.

Write work happens only on the handoff's issue branch and isolated worktree, only inside the brief's
allowed paths. Protected branches and `integration/*` are never direct write targets. A batch has one
active writer; role handoffs are sequential. A commit is evidence only after the required checks pass and its
SHA is included in the completion report.

A worker started in its worktree runs every git step as a plain single command from that directory:
`git add <paths>`, then `git commit -m "<title>"` in a separate call. It never writes `cd <path> && git`,
`git -C <path>`, `$VAR`, `$(...)` or a pipe around git: the runtime refuses such a command in an isolated
worktree session, and the commit hook cannot determine its checkout.

When the work needs a path outside the brief's `allowed_paths` (a registry, a generated pair, a test
of the changed code), do not write it and do not stop silently: return `outcome: blocked` with
`scope_extension: {"paths": [<repository-relative paths or globs>], "reason": "<why>"}` and no
change to those paths. The batch appends the extension and keeps its id (ADR 0045); the next
dispatch gets the wider `write_paths`.

When `git add`, `git commit`, `git rebase` or `git merge` fails because the worktree's Git admin
directory is read-only (`Unable to create '.../.git/worktrees/<name>/index.lock': Read-only file system`),
run the same step through the runtime with
`python .harness/orchestration/coordinator.py --repo <main checkout> worktree <command> --path <worktree> ...`:

- `commit --message "<title>"`, adding `--pathspec <path>` for each file of a partial commit;
- `rebase --onto <target> --upstream <old base>` for `git rebase --onto <target> <old base>`;
- `merge --revision <commit>`;
- after a conflict, edit the files the answer lists in `conflicts`, then `rebase --continue` or
  `merge --continue` (both stage every change of the worktree); `rebase --skip` drops the stopped
  commit. `--abort` exists, but the role rules that forbid aborting still apply.

This is the route the coordinator's preflight accepted, not a workaround. If such a command refuses,
stop with a `tooling_blocker` for it.

Never work around a hook, the safety classifier, the ledger or another tool that blocks a legitimate
action: do not repeat the blocked action in another command form, through another tool, a script
file, `eval` or another interpreter, or by splitting the command. Following the remedy the tool
itself names (such as the bounded summary wrapper) is not a workaround. Stop instead and return
`outcome: blocked` with a `tooling_blocker` object of three non-empty strings (a developer whose
commit was blocked adds `uncommitted_files` to it, see `developer.md`): `tool` (the hook or
tool that blocked, `safety-classifier` for an interruption by the safety classifier), `command`
(the exact command or action as it was invoked) and `message` (the tool's verbatim message, bounded
like check evidence). Only this field lets the coordinator classify the stop as `tooling`; free
text in `blockers.details` never does. Report a check the block kept from running as not run, never as
`fail`.

A read-only role (`architect`, `verification`, `code-review`, `review-standards`, `review-spec`, `review-unslop`, `pr-preparation`) that leaves part of its brief
undone lists each undone item in the completion report's `incomplete_items`, not in `blockers`:
`{"brief_item", "reason", "target_role"}`, in English, because the item reaches a later brief as
agent-to-agent protocol text. `brief_item` names the item as the brief states it, `reason` says why
it is undone, and `target_role` names the role that can finish it: the reporting role itself, or a
later role its own contract lists. When a tool kept the role from an item (for example, the safety
classifier interrupted the action), the item also carries its own `tooling_blocker` of three
non-empty strings, `tool`, `command` and `message`, under the rules above. Report the work that is
done as usual; the report is never accepted automatically while it lists an item. A writing role
never reports `incomplete_items`.

A brief's `carried_items` may hold `incomplete-item` entries; every role, developer included,
follows the same receiving rule. When an item's `source.role` is the role's own role (`source.route`
`narrowed-retry` or `tooling-retry`), the dispatch is a narrowed retry: do only the carried items,
and do not repeat the rest of the assignment. Otherwise, do each carried item within the ordinary
assignment. In both cases, name each `item_id` in `output` with the evidence that it is done, as its
`expected_evidence` asks. A read-only role lists an item that is still undone in `incomplete_items`
again; a writing role reports it as a blocker. A developer-retry whose brief carried items maps them
in `carried_item_closure` instead, as the developer contract describes.

Escalate instead of guessing when the requested scope is unclear or exceeds the brief's allowed
paths, required proof cannot be produced, a risk trigger applies without a stated gate, or the work needs credentials,
an irreversible action, or a policy decision. A blocked or failed attempt is not retried in place: the
coordinator creates a new dispatch with a new immutable brief. A developer retry starts from the
compact handoff in its prompt, the playbook's "Developer-retry handoff", as its only record of the
earlier attempt; the previous session's raw history never carries over.
