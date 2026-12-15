# Skill discovery in Claude Code and Codex

This page describes skill discovery in Claude Code and Codex. The installed set is physically
stored in `.harness/skills/`; the links in the project point to the same files. The paths
and hook wiring for these two runtimes are described below.

| Runtime | Project path | Global `start-project` and `integrate-project` |
| --- | --- | --- |
| Claude Code | `.claude/skills` → `.harness/skills` | `~/.claude/skills/start-project`, `~/.claude/skills/integrate-project` |
| Codex | `.agents/skills` → `.harness/skills` | `~/.agents/skills/start-project`, `~/.agents/skills/integrate-project` |
| Gemini CLI | `.agents/skills` → `.harness/skills` (`.gemini/skills` is not created) | `~/.agents/skills/start-project`, `~/.agents/skills/integrate-project` (`~/.gemini/GEMINI.md`) |

`harness init`, `adopt`, and `update` create or check the project links and write
`.harness/skills/REGISTRY.md` with the names, paths, and descriptions of the installed set.
`harness health` checks the integrity of the files and links. `bin/install-global.py` creates
the global profile and the links to `global-skills/start-project` and `global-skills/integrate-project`
for the selected runtime.

Skill discovery does not load the full body of a skill in every session: the runtime uses
the metadata to choose, and then reads the matching `SKILL.md`. The pinned
upstream files are preserved byte for byte; their frontmatter and invocation settings remain part of
the original skill. Project-owned integrations are described in `.harness/integrations.json` with
the path, SHA-256, runtime target, and activation check; secret values are not stored there.

The runtimes receive the project rules in `.claude/rules/` differently. Claude Code loads them
automatically. Codex and Gemini CLI do not read that directory and support no path-scoped rules:
`AGENTS.md` (for Codex) and `GEMINI.md` (for Gemini CLI, importing `@AGENTS.md`) tell them to read
each file in `.claude/rules/` at the start of every session. This is an explicit read through a
pointer, not automatic loading or enforcement (ADR 0039).

Project hooks connect to the same runtimes, but not through links to `.harness/skills/`:
`harness init`, `adopt`, and `update` merge the managed entries into `.claude/settings.local.json` for
Claude Code, `.codex/hooks.json` for Codex, and `.gemini/settings.json` (`BeforeTool`/`AfterAgent`,
excluding `AfterTool`) for Gemini CLI, and they do not touch user entries. Gemini CLI project hooks
run only after the project folder is trusted in `~/.gemini/trustedFolders.json` with `TRUST_FOLDER`
(ADR 0051). For Codex,
the critical guards and `require-bounded-check` are connected on `PreToolUse` for `Bash`, and the advisory
`targeted-check-reminder` is connected on `Stop` and `SubagentStop`. Codex sends file edits as `apply_patch`:
the critical guards `protect-hook-policy` and `block-scratch-outside-docs-tasks` are connected by the group
`apply_patch|Write|Edit` and check the patch paths through the `apply_patch_payload.py` adapter. The three
ChangeImpact hooks also handle native `apply_patch`; they do not see a shell `apply_patch <<'EOF'` call
through `Bash`. The reminder reads the touch log on
`Stop` and `SubagentStop`. Project hooks work after the user trusts the `.codex/` layer and
each hook by hash. The `hooks.policy` check in `harness health` shows wiring for each runtime.
For details, see [install-and-update](hooks/install-and-update.md).

The CLI and the sources may contain routes for other runtimes. They are not part of the declared
compatibility described on this page, because their operation was not verified in this project.

## Skill profiles

A skill profile narrows the set the runtime sees in the main checkout without removing skills from
`.harness/skills/`. The optional `.harness/skill-profiles.json` file describes the profiles;
`harness init`, `adopt`, and `update` install its JSON Schema next to it as
`.harness/skill-profiles.schema.json`.

The same commands build the profiles with one function: for each profile they create
`.harness/skill-profiles/<profile>/` with links to the skills in `.harness/skills/` and its own
`REGISTRY.md`, and they write the resolver result to `.harness/skill-profiles.lock.json`. When the file
sets `interactive`, the `.claude/skills` and `.agents/skills` links point to
`.harness/skill-profiles/<interactive>`; without `interactive` or without the profiles file they point
to `.harness/skills` as before. An invalid file stops the command with exit code 2 before the first
write, so already built directories stay unchanged.

`update` switches a discovery link that Harness created without `--force`. It does not replace a
foreign link or a directory in that place and names the path. The `files.skill_profiles` check of
`harness health` reports `warn` when the profile directories or the resolved file diverge from the
configuration, and `harness health --fix` rebuilds them with the same function as `harness update`.
A profile is not an access boundary: a skill outside the profile stays in `.harness/skills/`, and
`files.skill_snapshot` does not count the narrowed set as drift. `harness uninstall` removes the
profile directories, the resolved file, and the schema; `.harness/skill-profiles.json` is kept in the
backup.

### Subagents and in-process roles

A Claude Code subagent inherits the skill list of its parent session: its first request carries the
same `Skill` tool and skill descriptions as the parent's request. This was verified on Claude Code
2.1.332 (ADR 0044, hypothesis H5). Therefore a subagent cannot get its own profile: `harness update`
does not write the `skills` field into the frontmatter of `.claude/agents/*.md`, and the subagent
sees the set of the session that started it, including the skills outside the project.

In Claude Code, an orchestration role with `transport: in-process` runs as a subagent of the
coordinator session in the main checkout. Therefore it sees the `interactive` profile, or all of
`.harness/skills/` without it. The `worker.roles` and `worker.default` profiles from
`.harness/skill-profiles.json` do not narrow its set, although `dispatch create` pins a snapshot of the
role profile in the brief. These profiles are meant for an external worker with
`transport: external`: the worker adapter builds that worker's set from the brief snapshot (see
"External worker"). Here, too, a profile does not restrict access: the subagent can read any
`SKILL.md` by its path.

### External worker

An external worker with `transport: external` gets its role profile from the brief: `dispatch create`
pins in it the `skill_profile` snapshot with the SHA-256 of every `SKILL.md`. Before the launch, the
worker adapter (`claude_worker.py`, `codex_worker.py`, or `gemini_worker.py`) checks the SHA-256 of each `SKILL.md` in the
main checkout against the snapshot. If a skill changed after the approval, the adapter refuses the
launch and advises proposing the dispatch again (`coordinator.py dispatch propose`), so the worker
never gets a set that a human did not approve.

The adapter then builds the session directory `.harness/.sandboxes/skill-sessions/<dispatch>/` with
links to the profile's skills in `<main>/.harness/skills/` and saves the original state of the issue
worktree's `.claude/skills` and `.agents/skills` links in its `state.json`. The adapter sets the
`skip-worktree` flag on a tracked link and points the link at the session directory, and it creates
an absent link: without a link in a linked worktree, Claude Code finds the main checkout's set
through Git (ADR 0044, hypothesis H4). Therefore `git status` of the worktree stays clean, and the
switched links never reach `changed_files`. The adapter does not create a link that Git neither
tracks nor ignores: it refuses the launch and advises adding the path to `.gitignore`.

After the worker exits, the adapter returns the original targets and flags and removes the session
directory. It does the same when the runtime stops the worker with SIGTERM, for example at its
deadline. If the adapter was killed or crashed, `dispatch cancel --runtime-stopped` and recovery
(`batch resume-stop`, `batch rewind`) restore the links from `state.json`.
`dispatch publish` refuses when any batch commit changes `.claude/skills`, `.agents/skills`, or
`.gemini/skills`, and advises restoring the link and rebuilding the commit. When a project manually
creates `.gemini/skills`, `skill_session.py` switches and restores it in the worktree without
creating it when absent.

In two cases the adapter does not apply the profile: the worker sees the full set, and the reason
goes to stderr. A brief with `rebase_target_commit` (the rebaser and a developer-retry on the
`rebase-fix-forward` route) runs without the profile, because with `skip-worktree` set a rebase stops
when the target branch changes the links. The container executor (`HARNESS_EXECUTOR=docker`) also
runs without the profile: the session links point at host paths that may not exist in the container.
A profile does not restrict access: the worker can read any `SKILL.md` by its path.
