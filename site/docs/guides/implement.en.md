# /implement

`/implement` is a pipeline with explicit gates and approvals: dispatched roles write the
implementation, and the session coordinates. The route is enabled only by the `backend-orchestration`
capability ([orchestration](../backend-orchestration.md)); without it, use
[`/fast-implement`](fast-implement.md). The command is started manually and in a new, clean session.

## When to use

| Situation | Command |
| --- | --- |
| A task with independent boundaries or a mandatory independent check | `/implement` |
| A small task whose direction is not under discussion | `/fast-implement` |
| A bug whose cause has to be proved by a test first | [`/fix-bug`](fix-bug.md) |
| A human does the implementation from a ready guide | [`/to-guide`](../skills/to-guide.md) |

The command takes exactly one ticket with the [labels](../reference/labels.md) `afk` and `pipeline::full` and
brings it to a terminal state before starting another. There is no shortened path between review and QA; the
shortened path is called `/fast-implement`.

## Pre-flight

1. **Blockers.** Check that the ticket has no open blockers; otherwise the work stops.
2. **State label.** Replace the current `status::*` with `status::in-progress` before creating the
   branch and making any edits, and check that it is the only one.
3. **Integration ref.** Take the branch from the ticket's `## Integration Branch` section; if there is
   none, from its `## Git base` section; if there is neither, from the same section of the parent
   epic. A missing value for a ticket that has an epic is a blocker. A ticket without an epic uses the
   project's `base_branch`.
4. **Issue worktree.** Create the ticket's [worktree](../concepts/worktrees.md) from the integration branch: `batch create`
   refuses to work with a worktree that is not in `git worktree list`.
5. **Scope.** Run `batch preflight` with the same flags that will go to `batch create`, including
   `--allowed-path` and the Definition of Done items. The TDD requirement is recorded as a separate DoD
   item.
6. **Route cost.** After `batch preflight`, the coordinator compares the `pipeline::full` label with the actual
   size. If all expected files are documentation or skill texts, or the story points do not exceed
   `story_points.fast_threshold`, it offers to change the label to `pipeline::fast` and move to
   `/fast-implement`. You decide; the coordinator does not change the label itself.
7. **Flow.** If the project has `.harness/flows.json`, the coordinator chooses the ticket's
   [flow](custom-flows.md) and shows you its name, the reason for the choice and the stages before
   `batch create`. The name comes from the ticket's `## Flow` section, or from `default_flow` if there is none.
   The coordinator stops and asks you if the flow does not fit the ticket's paths, or if the ticket names no
   flow and `default_flow` is `builtin-backend`. The
   [Several flows in one project](flow/multiple.md) chapter describes how to choose a flow for different parts
   of a project.

## Gates

The table describes the standard flow. A project flow replaces this order with its own stage graph.

| Gate | What happens | Decision | Artifact |
| --- | --- | --- | --- |
| architect | The plan: seam, boundaries, order of edits | by `approval_policy` | the accepted architect report |
| developer | Implementation by the plan, tests before code | by `approval_policy` | candidate commit |
| code-review | [Review](code-review.md) on two axes, Standards and Spec, independently | by `approval_policy` | the review report on both axes |
| qa | A [clean-room run](orchestration/qa.md) on the pinned candidate, Release Gate | by `approval_policy` | QA evidence for the SHA |
| publish | The accepted SHA is declared published | by `approval_policy` | the publication record |

The order is strict: the coordinator rejects `dispatch create --role developer` until the batch has
an accepted architect report. The approval policy is set by
[`approval_policy`](../getting-started/settings/orchestration/policies.md). The default is `manual_all`: a human
approves every step. With `auto` the coordinator accepts the gates itself, but the list of stops (integrity,
budget, no recovery route) stays closed, and only a human can lift a stop.

If [mutation QA](mutation-qa.md) is enabled in `project.json` (`quality_metrics.mutation.mode` is `advisory` or
`blocking`), the `mutation-qa` phase runs between `qa` and `publish`.

<figure class="ah-diagram">
  <div class="ah-diagram-bar">
    <figcaption>The five pipeline gates. The diagram shows manual approval.</figcaption>
    <button class="ah-diagram-expand" type="button" aria-haspopup="dialog">Expand</button>
    <a class="ah-diagram-open" href="../../assets/diagrams/implement-gates.html" target="_blank" rel="noopener">Open separately ↗</a>
  </div>
  <iframe class="ah-diagram-frame" data-theme-sync src="../../assets/diagrams/implement-gates.html" title="/implement: gates and approval" loading="lazy"></iframe>
</figure>

## Hybrid publication contract

The developer creates a candidate commit; the work report stays `reported` until a decision
under `approval_policy`. Publication is a separate dispatch with the `publish` purpose: it is assigned
to the developer, and the coordinator pushes the accepted SHA with `dispatch publish`. A person then
separately invokes
[`/to-pull-requests`](../skills/to-pull-requests.md). The agent opens the PR only after explicit confirmation. The `integration next` command names the next step from the
integration record. The adapter only transports what is already approved: it does not decide what to
publish, and it does not open a PR.

## Liveness and recovery

- **Model self-report.** As its first action, the role confirms the active model. A mismatch with the
  model in the brief moves the dispatch to `blocked`, and the report is not accepted.
- **Heartbeat and watchdog.** The role sends a heartbeat, and the coordinator polls the status; a
  silent dispatch is raised to a human as a blocker.
- **Early blocked report.** The developer may report a blocker before the commit and name a recovery
  route; the coordinator does not invent a commit in its place.
- **Stopping and cancelling are a human decision.** `batch resume-stop` resumes the batch after a recorded
  stop, `batch rewind` selects an earlier gate without changing Git history, and `batch abandon` closes a dead-end batch.
  All three need approval and a reason. The [Recovery](orchestration/recovery.md) chapter describes when to
  choose which.
- **The state is not edited by hand.** The state in `.harness/orchestration/state/` is read only through
  the CLI: it is an audit trail, not a working file.

<figure class="ah-diagram">
  <div class="ah-diagram-bar">
    <figcaption>How a dispatch moves between states and where a human decision is needed.</figcaption>
    <button class="ah-diagram-expand" type="button" aria-haspopup="dialog">Expand</button>
    <a class="ah-diagram-open" href="../../assets/diagrams/dispatch-lifecycle.html" target="_blank" rel="noopener">Open separately ↗</a>
  </div>
  <iframe class="ah-diagram-frame" data-theme-sync src="../../assets/diagrams/dispatch-lifecycle.html" title="The lifecycle of a dispatch and a batch" loading="lazy"></iframe>
</figure>

## Add-ons on top of the pipeline

| When | What |
| --- | --- |
| After publish | `/to-pull-requests` — the PR and wrap-up: branch check, PR body, closing the ticket |
| A PR body is needed | the [`pr-composer`](../agents/pr-composer.md) subagent fills the template and returns the path to the file |
| A `hitl` ticket | `/to-guide` prepares a guide with prompts for manual implementation |
| Before the first pipeline run | [`/setup-labels`](../skills/setup-labels.md) creates the labels in the tracker once |
| A closed epic | [`/delivery-stats`](../skills/delivery-stats.md) shows the cost of the work on the epic |

`/to-pull-requests` and `/to-guide` do not start automatically: a human calls them.

## Coordinator commands

```bash
python3 .harness/orchestration/coordinator.py --repo . batch list --open --ticket '#102'
python3 .harness/orchestration/coordinator.py --repo . batch decision-packet --batch <batch-id>
python3 .harness/orchestration/coordinator.py --repo . dispatch status --batch <batch-id> --stale-after 3600
python3 .harness/orchestration/coordinator.py --repo . ledger validate --full
```

`batch decision-packet` collects compact evidence for approval, `dispatch status` shows the liveness
of the roles, and `ledger validate` checks the integrity of the audit chain. All these commands are
read-only.

<span id="next"></span>

## See also {#see-also}

- [Enable and configure](orchestration/setup.md): what to prepare before the first run: the runtime, roles and access.
- [Run and report](orchestration/run.md): how a batch is created, roles start and reports are submitted.
- [Decisions and retries](orchestration/decisions.md): how to accept a report, return the work or block a step.
- [QA gate and Release Gate](qa-gate.md): which evidence is needed before the PR and before the merge.
- [The implement skill](../skills/implement.md): the exact order of the steps the coordinator performs.
- [Error stops and RCA](../concepts/error-stops.md): what happens after an error with no known fix.
