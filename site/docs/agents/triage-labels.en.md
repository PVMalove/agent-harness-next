# Triage Labels { #triage-labels }

The delivery workflow is in [git-workflow.md](git-workflow.md). This guide is the authoritative vocabulary for triage labels.

This repo does **not** use the upstream `mattpocock/skills` canonical five-role vocabulary (`needs-triage` / `needs-info` / `ready-for-agent` / `ready-for-human` / `wontfix`) as literal labels. `triage/SKILL.md` (`.harness/skills/triage/`) speaks natively in the namespaced taxonomy below — this file is the reference, not a translation table. Every axis, including `type::*`, uses this repo's own enterprise-style values rather than upstream's.

## The taxonomy { #the-taxonomy }

Every triaged issue carries exactly one label from each of the first three axes below, except while it carries `status::specs` — execution mode isn't decided yet at that stage (see [State machine](#state-machine)). A PR follows [PR kind](#pr-kind-pr-pull-requests-only) instead.

### 1. Type (`type::*`) { #1-type-type }

| Label | Color | Meaning |
| --- | --- | --- |
| `type::bug` | red `#d73a4a` | Something is broken; the fix goes into the epic's `integration/*` branch |
| `type::feature` | light cyan `#a2eeef` | New feature or improvement |
| `type::refactoring` | light gray `#cfd3d7` | Internal restructuring, no behavior change |
| `type::chore` | pale blue `#bfd4f2` | Maintenance, tooling, or dependency upkeep |
| `type::security` | violet `#7057ff` | Security fix or hardening |
| `type::performance` | peach `#f9d0c4` | Performance improvement |
| `type::hotfix` | bright red `#e11d21` | Urgent fix of a released version; it goes into `release/X.Y` of the latest released line unless an older line is chosen explicitly |

### 2. Execution mode — who does the work { #2-execution-mode-who-does-the-work }

| Label | Color | Meaning |
| --- | --- | --- |
| `hitl` | yellow `#fbca04` | Human-in-the-loop — needs review, testing, or approval from you |
| `afk` | light blue `#54c1e8` | Away-from-keyboard — an agent can complete it alone |

Documentation tickets — those that change only `docs/`, `site/`, `README.md`, and `CHANGELOG.md` —
get `hitl`, not `afk`: a person reads the result and decides whether the text is ready to publish.
[`/implement`](../skills/implement.md) and [`/fast-implement`](../skills/fast-implement.md) do not take such tickets into the afk pipeline.

### 3. Status (`status::*`) — where it sits in the pipeline { #3-status-status-where-it-sits-in-the-pipeline }

| Label | Color | Meaning |
| --- | --- | --- |
| `status::specs` | purple `#5319e7` | Design/spec-writing: an epic or large task being turned into a spec and decomposed into tickets. Too early to take into development. |
| `status::ready` | green `#0e8a16` | Fully specified, ready to be picked up |
| `status::in-progress` | blue `#1d76db` | Currently being worked on in an active session |
| `status::blocked` | red `#b60205` | Blocked by a dependency, or waiting on more info from you |
| `status::done` | green `#2ea44f` | Terminal value: the merge is confirmed. It replaces `status::in-progress` before the ticket closes, so the ticket still carries exactly one `status::*` label. An epic gets it in place of `status::specs` after the confirmed merge of its integration PR into `base_branch`. On GitLab the previous label with the same `key::` prefix is removed explicitly, by the same replacement rule as [State machine](#state-machine) step 5. |

### Context labels — applied when relevant { #context-labels-applied-when-relevant }

| Label | Color | Applied by | Meaning |
| --- | --- | --- | --- |
| `task-report::required` | gray `#6a737d` | [`/publish-epic`](../skills/publish-epic.md), [`/to-tickets`](../skills/to-tickets.md) — acted on by [`/to-pull-requests`](../skills/to-pull-requests.md) | Agent must post a completion report before closing. Not part of `triage`'s own state machine — see `/to-pull-requests`'s SKILL.md. |
| `resolution::wontfix` | gray `#c2c2c2` | [`/triage`](../skills/triage.md) | The request was explicitly rejected. Applied at close time; see `.out-of-scope/` handling in `triage/OUT-OF-SCOPE.md`. |
| `rca::done` | lavender `#d4c5f9` | The RCA phase of [`/diagnosing-bugs`](../skills/diagnosing-bugs.md) | A root-cause analysis was completed for this bug. It goes next to `type::bug`, never instead of it: the type axis stays as it is. |

### 4. Priority (`priority::*`) — optional, purely informational { #4-priority-priority-optional-purely-informational }

Nothing consumes this automatically yet; it exists so a maintainer can flag urgency.

| Label | Meaning |
| --- | --- |
| `priority::p0` | Critical — drop everything |
| `priority::p1` | High |
| `priority::p2` | Medium |
| `priority::p3` | Low |

### 5. Severity (`severity::*`) — optional, purely informational { #5-severity-severity-optional-purely-informational }

Nothing consumes this automatically yet; it exists so a maintainer can flag impact.

| Label | Meaning |
| --- | --- |
| `severity::s1` | Critical impact |
| `severity::s2` | Major impact |
| `severity::s3` | Minor impact |
| `severity::s4` | Trivial impact |

### 6. Environment (`env::*`) — target-project only, optional { #6-environment-env-target-project-only-optional }

Which deployed environment an issue or PR relates to; for projects that track deployments.

| Label | Meaning |
| --- | --- |
| `env::prod` | Production |
| `env::staging` | Staging |
| `env::qa` | QA |
| `env::dev` | Development |

Epic grouping uses no label: a ticket decomposed from an epic is linked to it through the tracker's parent link — a GitHub **sub-issue**, or on GitLab a `## Parent: #<epic>` section in the ticket's description plus a `relates_to` issue link — the same mechanism [`/wayfinder`](../skills/wayfinder.md) uses for its map/ticket relationship — see [issue-tracker.md](issue-tracker.md#wayfinding-operations). `wayfinder:map` and `wayfinder:<type>` (`research`/`prototype`/`grilling`/`task`) remain `/wayfinder`'s own separate namespace, colors below — but a Wayfinder ticket (not the map itself) also carries the matching `hitl`/`afk` label plus `status::ready`, moved to `status::in-progress` on claim: the same two axes as everywhere else in this taxonomy, applied by `/wayfinder` itself rather than by `/triage`. `status::specs` and `wayfinder:map` are not the same thing: the former is a triage state on an epic issue, the latter is Wayfinder's own map artifact — the map never carries a `status::*` label.

| Label | Color | Meaning |
| --- | --- | --- |
| `wayfinder:map` | dark blue `#0052cc` | The map issue itself — Destination, Notes, Decisions-so-far, the fog. |
| `wayfinder:research` | green `#00875a` | AFK ticket type — reading docs/APIs/local resources to surface a fact. |
| `wayfinder:prototype` | orange `#ff8b00` | HITL ticket type — a cheap concrete artifact to react to. |
| `wayfinder:grilling` | violet `#6554c0` | HITL ticket type — a conversation, the default case. |
| `wayfinder:task` | slate `#8993a4` | HITL-or-AFK ticket type — manual work that unblocks a decision. |

### Pipeline hint (`pipeline::*`) — `afk` only { #pipeline-hint-pipeline-from-story-points-afk-only }

A separate namespace, independent of `hitl`/`afk` and `status::*`. `/to-tickets` assigns every `afk` ticket a Fibonacci story-point score (Planning Poker: one primary pass, plus a second cheap advisory pass when the score lands in the gray zone) and derives one of these labels from it on the STOP-AND-ASK gate, where a developer can override the label without changing the score. `/triage` is the second source: for an `afk` issue it proposes `pipeline::fast` (a small change with a settled direction) or `pipeline::full` with a reason, and applies the one the maintainer agrees to; it computes no story points. `hitl` tickets never receive a `pipeline::*` label. The scale and thresholds come from the optional `story_points` field in [`.harness/project.json`](../getting-started/settings/project.md) (schema: `.harness/project.schema.json`); without it, `/to-tickets` falls back to `≤3` fast, `≥5` full, gray zone `4`.

| Label | Color | Meaning |
| --- | --- | --- |
| `pipeline::fast` | pale blue `#c5def5` | Score `≤ fast_threshold` and `Execution: afk` — the short `/fast-implement` path, no gates. |
| `pipeline::full` | orange-red `#d93f0b` | Score `≥ full_threshold` — the gated `/implement` pipeline. |

### PR kind (`pr::*`) — pull requests only { #pr-kind-pr-pull-requests-only }

A separate axis for pull and merge requests, independent of the issue axes above. Every PR carries exactly one `pr::*` label.

| Label | Color | Meaning |
| --- | --- | --- |
| `pr::ticket` | blue `#0075ca` | A PR of one ticket, including a ticket without an epic that goes straight to `base_branch`. It inherits the ticket's `type::*` label. |
| `pr::integration` | dark teal `#006b75` | Any PR whose head is an `integration/*` branch, whatever its target. It carries no `type::*` label. |
| `pr::sync` | slate violet `#5f4b8b` | A Sync-PR that carries released changes on: from `release/X.Y` into `base_branch`, then from `base_branch` into each open `integration/*` branch. It carries no `type::*` label and no closing keyword, and closes no ticket. |

## State machine { #state-machine }

An unlabeled issue is implicitly "needs triage" — there's no dedicated label for that state.

1. Triage analyzes the issue: determine `type::*`, and either `hitl`/`afk` (plus the agreed `pipeline::*` for `afk`) or — if the issue is epic-sized and needs decomposition before anything is actionable — route it to `status::specs` instead and point the maintainer at [`/to-spec`](../skills/to-spec.md).
2. `/publish-epic` applies `status::specs` when it publishes a new epic after `/to-spec`.
3. Once specified, place the ticket in `status::ready` (nothing blocking it) or `status::blocked` (a dependency, or missing info from you — either way, post triage notes).
4. `status::blocked` → `status::ready` once the blocker clears or you reply. A blocker clears only when its predecessor is closed, and the predecessor is closed only after its merge is confirmed; a push, publish, accepted QA or an open PR does not clear it.
5. `status::ready` → `status::in-progress` when a session (agent or you) picks it up — `/implement` and `/fast-implement` set this in pre-flight, before the issue branch or any file edit. The label is replaced, never added: a ticket carries exactly one `status::*` label. On GitLab Free a `key::value` label is an ordinary label — mutually exclusive scoped labels are a Premium feature — so every replacement removes the previous label with the same `key::` prefix explicitly (`--unlabel`), exactly as `--remove-label` does on GitHub.
6. Merged and closed → after the developer confirms the merge and `/to-pull-requests` proves it from the PR/MR state, `status::done` replaces `status::in-progress` by the replacement rule of step 5, and the ticket is then closed (a `Closes #<ID>` ticket the tracker already closed at the merge gets the label right after the close is verified). A ticket merged into `integration/*` is closed at once, not at the integration PR. In the same step `/to-pull-requests` moves every open ticket whose blockers are now all closed from `status::blocked` to `status::ready`.
   After the developer confirms the merge of an epic's integration PR into `base_branch`, `/to-pull-requests --release <epic>` proves it from the PR/MR state, and an epic moves from `status::specs` to `status::done` by the same replacement rule; an integration PR into another `integration/*` branch leaves the epic open and its labels unchanged.
7. Rejected at any point → apply `resolution::wontfix`, drop the `status::*` label, close.
8. The [web console](../demo/index.md)'s task board moves a ticket through `harness ticket-status <repo> --spec <spec> --ticket <ref> --to <column>`, which checks the move itself and replaces the label as in step 5: Backlog → Ready only when every blocker is closed (step 4), Ready → Backlog and Ready → In progress, In progress → Ready only without an active batch. A move to Backlog writes `status::blocked`, the one Backlog label that keeps exactly one `status::*` label. Every other move, and any move into Review / QA or Done, is refused without a write: those columns follow the batch, the PR and the closed state.

Apply `task-report::required` by default when `/publish-epic` publishes an epic or `/to-tickets` creates a ticket, unless told to skip it.

## Local markdown tracker { #local-markdown-tracker }

A local-markdown-tracked ticket (`.scratch/<feature>/issues/NN-*.md`) has no GitHub/GitLab labels — the axes above go in explicit fields in that file instead:

```markdown
**Category:** type::bug / type::feature / type::refactoring / type::chore / type::security / type::performance / type::hotfix
**Workflow:** status::specs / status::ready / status::in-progress / status::blocked / done
**Execution:** hitl / afk (omit while **Workflow:** is status::specs)
**Story Points:** Fibonacci score (afk tickets only; omit the line entirely for hitl tickets)
**Pipeline:** pipeline::fast / pipeline::full (afk tickets only, derived from Story Points or agreed in /triage; omit the line entirely for hitl tickets)
**Task report:** required (omit the line entirely if not required)
```

This field block is the vocabulary that [issue-tracker.md](issue-tracker.md)'s `Workflow:` line refers to. Wayfinder's own `Status: claimed/resolved` line (same source doc) is an orthogonal claim/lock marker for the file and coexists with these fields rather than replacing them.

`status::*`'s values are the same strings as the GitHub/GitLab labels, except that the terminal value is written `done` rather than `status::done`, and `/to-pull-requests` sets it after the developer confirms the merge of the issue branch. `/implement` and `/fast-implement` end at the pushed issue branch, then offer `/to-pull-requests`. Remote tickets close only after their change is actually merged: GitHub auto-closes `Closes #<ID>` for a default-branch PR, while GitLab's pattern can be disabled or customized; verify either result. An integration-branch PR is closed explicitly after its confirmed merge (see [git-workflow.md](git-workflow.md)). There's no sub-issue mechanism for the local tracker; a decomposed ticket instead lives under the feature's `.scratch/<feature-slug>/issues/` directory (see [issue-tracker.md](issue-tracker.md)) — that directory itself is the grouping, no separate epic-folder or field needed for it.

## Adapting this taxonomy per project { #adapting-this-taxonomy-per-project }

This is the taxonomy `engineering-suite` ships by default — it's a design choice (namespaced multi-axis labels), not a hardcoded requirement. Renaming an axis or adding project-specific context labels means editing this file **and** `triage/SKILL.md` — the skill speaks the vocabulary documented here as hardcoded prose, not as data read from this file at runtime. Run [`harness lock-project-skills`](../reference/cli.md) afterward so the customization is recorded as intentional provenance, rather than left as drift a future `harness update --force` could silently overwrite.

## See also {#see-also}

- [Labels](../reference/labels.md): a short table of ticket and PR labels.
- [/triage](../skills/triage.md): the project version with the `type::*` and `status::*` labels.
- [/setup-labels](../skills/setup-labels.md): how to create the project labels in the tracker.
- [/to-tickets](../skills/to-tickets.md): the project version with the epic, the estimate and the route label.
- [Issue tracker](issue-tracker.md): the GitHub, GitLab and local tracker commands.
- [Git workflow](git-workflow.md): branches, commits, the PR body template and ticket closure.
