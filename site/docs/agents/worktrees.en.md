# Parallel work: git worktrees { #parallel-work-git-worktrees }

This guide covers user-managed parallel worktrees and the issue worktree that a coordinator
prepares before `batch create`. The coordinator protocol is in `.harness/orchestration/playbook.md`.

For running more than one feature branch at once without one session's dirty working tree stepping on another's, use Claude Code's native `EnterWorktree` / `ExitWorktree` tools — not manual `git worktree add` + a separate terminal multiplexer. Where `tmux` is installed, `EnterWorktree` attaches a `tmux` session to the worktree automatically and `ExitWorktree` manages its lifecycle (`keep` leaves it running, `remove` kills it) — nothing to configure either way. Where it isn't (e.g. no `tmux`/no full Linux distro under WSL), `EnterWorktree` still gives the same isolation without it.

## When to use it { #when-to-use-it }

Only when explicitly asked — by the developer directly, or by this doc. Don't reach for a worktree on a normal single-branch task; the regular issue-branch + PR flow in [git-workflow.md](git-workflow.md) covers that. Use a worktree when the developer wants to work on (or have an agent work on) more than one ticket in parallel, so each gets its own working directory and branch instead of sharing one.

For a subagent spawned via the `Agent` tool to work on an independent ticket in parallel, pass `isolation: "worktree"` on that call instead of manually creating one — same underlying mechanism, scoped to that subagent.

## Conventions { #conventions }

Five mandatory items below — "A session that only provisions a worktree…", "Never change tool configuration…", "Inside a worktree session, run git…", "Open write access…" and "Everything else in git-workflow.md…" — ship as the runtime rule `.claude/rules/worktree-conventions.md` (source `harness/project/rules/worktree-conventions.md`). Claude Code loads it automatically; Codex reads it through the pointer in the Runtime section of `AGENTS.md`. The installed `.harness/instructions/worktrees.md` has a pointer item in their place, and one more item with command examples for Git inside a worktree session.

- **Branch naming still applies.** `EnterWorktree`'s `name` parameter drives the new branch name, but it is not copied verbatim: the runtime has been observed to prefix it and to replace `/`, turning `feature/issue-366-checkout-quote` into `worktree-feature+issue-366-checkout-quote` — which does not satisfy `branch_pattern` in [`.harness/project.json`](../getting-started/settings/project.md) (see [git-workflow.md](git-workflow.md#2-workflow-sequence)). Check the branch the tool actually created and rename it before committing anything. Don't let it default to a random name for ticket work.
- **A session that only provisions a worktree for someone else does not enter it.** `EnterWorktree` is for a session that will do the work in that branch itself. A coordinator session driving [`coordinator.py`](../skills/coordinator.md) is not that: its state lives in `.harness/orchestration/state/` relative to the repository root it passes as `--repo`, so switching into the worktree forks that state into a second copy and hides the batch from the root. Such a session creates the tree with `worktree create` (see the [issue worktree procedure](../skills/implement.md#issue-worktree)), stays in the main checkout, and passes only the path on to the batch. The one exception is the pair that opens write access (see Session write access in the [issue worktree procedure](../skills/implement.md#issue-worktree)): `EnterWorktree` with `path`, then `ExitWorktree` with `action: keep`. The pair returns the session to the main checkout before the next coordinator command.
- **Never change tool configuration to make a worktree behave.** Editing `.claude/settings.local.json` — `worktree.baseRef` included — to steer one task alters the project for every later session. If the default base ref is wrong for the task, create the tree explicitly from the ref you want instead.
- **Base ref**: a fresh worktree for a child ticket branches from the epic's recorded `origin/<integration-branch>`; an epic-less task uses `origin/<base_branch>` from `.harness/project.json`. Use the current local `HEAD` only when the task specifically requires it (`worktree.baseRef` setting).
- **Everything else in [git-workflow.md](git-workflow.md) still applies inside a worktree** — TDD, [`qa-gate`](../skills/qa-gate.md) before opening a PR, the PR confirmation checkpoint, never merging. A worktree changes *where* the work happens, not the process.
- **Cleanup**: once a ticket in a worktree is done and its PR is merged (or the ticket is abandoned), exit with `ExitWorktree`. Use `remove` for a finished/abandoned ticket, `keep` only if the developer wants to return to it later. Don't leave worktrees accumulating under `.claude/worktrees/`.
- **Managed harness worktrees**: create coordinator and CLI-owned issue checkouts under the main checkout's `.harness/.sandboxes/worktrees/`. Preview stale clean worktrees with `harness cleanup <repo> --mode hard`; `--apply --confirm HARD` removes eligible directories and their local branches. Worktrees on `integration/*` branches and clean detached-HEAD worktrees (e.g. for code review) qualify too once their commits are on `origin`; detached worktrees have no branch to delete. Ledger-referenced, dirty, current, and unpushed worktrees stay in place. Remote branches stay in place.
- **Inside a worktree session, run git as a plain single command from the worktree directory.** A session isolated in a worktree (Claude Code `EnterWorktree`, or a worker started there) gets only git commands it can verify: no `cd <path> && git ...`, no `git -C <path>`, no `$VAR`, `$(...)` or pipes around git, no chain of several git commands in one call. Otherwise Claude Code refuses the command with "names git in a form too complex" or "redirects git to the shared checkout via -C". Write each step as its own call: `git add <paths>`, then `git commit -m "<message>"`, then `git push origin <branch>`. A coordinator in the main checkout keeps `git -C <absolute worktree path>` and never `cd`s into a worktree.
- **Open write access to the git metadata before the first commit.** A sandbox sees `.git/worktrees/<name>` read-only (`index.lock: Read-only file system`) until the session opens access: in Claude Code call `EnterWorktree` with `path=<worktree>`; a coordinator that stays in the main checkout calls `ExitWorktree` with `action: keep` right after it. Never create a worktree with a raw `git worktree add` from a sandbox: `coordinator.py worktree create` runs Git through `harness-runtime` outside the sandbox.

## User worktree skill profile { #user-worktree-skill-profile }

When the project's [skill profiles](../getting-started/settings/skill-profiles.md) set `interactive`, the discovery
links of the main checkout point at that profile. A user worktree gets the same profile only through a command;
nothing runs it at session start:

```bash
harness worktree-skills <repo> <worktree>           # apply the interactive profile
harness worktree-skills <repo> <worktree> --clear   # restore the original links
```

- The worktree must be registered in `git worktree list` of `<repo>`; otherwise the command refuses.
- The command points `.claude/skills` and `.agents/skills` at `<repo>/.harness/skill-profiles/<interactive>`. It sets
  `skip-worktree` on a tracked link and creates a missing link only when Git ignores the path, so `git status` stays
  clean. A repeated run changes nothing.
- Before a rebase or a checkout that changes these links, run the command with `--clear`. It restores the original
  link targets and index flags recorded in the worktree's git directory.
- Without `interactive`, the command reports it, exits with code 0, and leaves the links unchanged.
- The profile narrows the startup context, not access: an agent can still read any `SKILL.md`.

## Coordinator issue worktree { #coordinator-issue-worktree }

The coordinator (`/implement`) owns the procedure for the issue worktree: `worktree create`,
`harness worktree-venv`, session write access, auto-gc, recovery after a partial failure and the
choice of the worker checkout. Its source for agents is
`.harness/skills/implement/references/issue-worktree.md` (installed with `engineering-suite`); the
translation is in the [implement skill description](../skills/implement.md#issue-worktree).
Two refusals of this procedure have [FMEA catalog](../concepts/fmea.md) entries:
`worktree-not-registered` (the path is not in `git worktree list`; the message names the
registration command) and `worktree-lost` (the worktree directory vanished during a dispatch; the
message names the recovery command).

## Worker checkout environment { #worker-checkout-environment }

A worker prepares the issue worktree without touching the main checkout's environment:

- **Python checks** (`make lint` and the brief's pytest commands): the coordinator runs `harness worktree-venv <repo> <worktree>` once. A worktree checkout, rebase or merge gives `pyproject.toml` and `uv.lock` a new mtime without changing them; never re-sync the linked venv for that, and never shift file mtimes to hide it. In the harness repository, `make` runs `scripts/sync_dev_venv.py` instead of `uv sync`: for a linked venv it compares both files with the main checkout. When they are the same, no sync is needed. When they differ, the script removes the link and creates the worktree's own venv in its place from the worktree's lock files; the main checkout's venv does not change.
- **Browser e2e (Playwright):** under the sandbox the home cache (`~/.cache/ms-playwright`) is read-only, so `playwright install` fails there. Set `PLAYWRIGHT_BROWSERS_PATH` to the main checkout's `.harness/.sandboxes/cache/ms-playwright`; for `npm ci`, `~/.npm` is read-only too, so pass `npm_config_cache=<main>/.harness/.sandboxes/cache/npm`. Build the frontend before every e2e run: a spec on an older build reports old failures. In the harness repository, `npm run test:e2e` in `harness/console/frontend` does all three: it builds `dist`, picks the browser directory, installs Chromium (a no-op when it is there), and runs Playwright with the arguments after `--`.
- **Network for a first install:** `registry.npmjs.org` for `npm ci`; `cdn.playwright.dev` and `storage.googleapis.com` (Chrome for Testing) for Chromium. Add them to the sandbox's allowed domains for that command. Without them, the worker reports the e2e check as `not_run` and names the blocked host.

## Worktree resource profile { #worktree-resource-profile }

You can manually apply a resource profile from `profiles` in the main checkout's
`.harness/flows.json` to a registered worktree, so that an agent there discovers only the selected
skills, rules and agents. Neither `git worktree add`, nor Git hooks, nor SessionStart apply a
profile: without the command a worktree keeps the full set. A [flow](../guides/custom-flows.md) stage is the exception:
before a worker launch the coordinator applies the profile pinned to the stage by itself, and removes the previous one
when the stage has no profile.

```bash
harness worktree-profile <repo> <worktree> --profile <name>   # apply or switch a profile
harness worktree-profile <repo> <worktree> --reset            # return the full set
harness worktree-profile <repo> <worktree> --recover          # finish an interrupted switch
```

- **Individual links.** Each profile resource gets its own managed link: a skill in
  `.claude/skills` (Claude Code) and `.agents/skills` (Codex), a rule in `.claude/rules`, an agent in
  `.claude/agents`. Codex does not read `.claude/agents`, so only Claude Code sees agent resources.
  All four roots become ordinary directories, so an explicitly empty profile (`"resources": []`)
  leaves them empty: the command creates no link to the full set.
- **Immutable snapshot.** The links point not at the source but into a snapshot of the profile's
  resources in `.harness/.sandboxes/resource-snapshots/<id>/` of the main checkout. The snapshot is
  read-only and keeps `provenance.json` with the source and the SHA-256 of every file, and for a Git
  source also the license files from the repository root. Editing a source does not change what the
  agent sees: a new snapshot appears only with another `--profile`. Before a worker launch the
  snapshot is checked: a deleted or changed file, a missing snapshot or a link away from its recorded
  target stops the launch. Another `--profile` restores the snapshot from the same bytes.
- **Snapshot cleanup.** `harness resource-snapshots <repo> --prune` removes only snapshots that no
  applied profile, interrupted-switch journal or run pin holds.
- **Claude Code limitation.** What Claude Code discovers with a directory root is not verified.
  A check on Claude Code 2.1.332 showed that when a linked worktree has no
  `.claude/skills`, Claude Code finds the main checkout's full skill set through Git. The case where
  `.claude/skills` is an existing empty directory or a directory of individual links was not
  checked, so `harness health` still reports profile isolation for Claude Code as not guaranteed.
  For Codex, the same check confirmed that it takes skills from the
  worktree's own `.agents/skills`.
- **Foreign entries stay.** The command removes and creates only the links listed in its manifest
  in the worktree's Git directory. A user file or link with the name of a future link, a foreign
  root link, or a path Git does not ignore stops the command before the first write.
- **Reset.** `--reset` removes the managed links and returns each root to its original state: the
  `../.harness/skills` link comes back, an empty directory the command created is removed, and a
  directory with user entries stays. When a root that was a link holds user entries, the reset
  refuses and asks you to move them.
- **Switch under a lock.** While the command switches a profile, a worker launch in that worktree
  is refused. An interrupted switch leaves a journal: the next run of the command on the same host
  brings the worktree to the previous or the new profile by itself, and a journal of another host
  requires an explicit `--recover`. A worker does not start in a worktree with a journal either and
  names `--recover`.
- **Compatibility.** `worktree-profile` and `worktree-skills` refuse each other: remove one profile
  first (`--reset` or `--clear`), then apply the other. A worker with a role skill profile from its
  brief does not start in a worktree with an applied resource profile.
- **Install and update.** `harness init`, `adopt` and `update` in a worktree with a profile leave the
  `.claude/skills` and `.agents/skills` roots alone and do not change `.harness/flows.json`. The
  command refuses before the first write when a profile switch was interrupted (run `--recover`
  first), the manifest cannot be read, or an install path matches a managed profile link: otherwise
  the write would go through the link into a main checkout file. In the last case run `--reset`,
  repeat the command, and apply the profile again. `harness update` of the main checkout leaves the
  roots of a linked worktree alone; when it removed a resource source, `harness health` in the
  worktree reports a damaged profile.
- **Diagnostics.** The `files.worktree_profile` check in `harness health` tells four cases apart:
  `skipped` — no profile is applied and runtimes find the full set; `ok` — the profile is settled;
  `warn` — the profile roots hold user entries that the agent sees along with the profile; `fail` —
  the profile is damaged (the fix names the reapply command), a switch was interrupted
  (`--recover`), or the manifest cannot be read. With an applied profile the check lists the external
  discovery roots (`~/.claude/skills`, `~/.agents/skills`, `~/.gemini/config/skills`) and whether
  each exists: the profile does not filter them and does not isolate a runtime. In a worktree with a
  profile, `files.discovery_links` does not require links to the full set.

Do not switch a profile while a worker runs in the worktree. A profile narrows what an agent
discovers; it is not a sandbox and does not restrict access to the filesystem, the network, or
global runtime resources.

## See also {#see-also}

- [Worktrees](../concepts/worktrees.md): when you need a second working copy of the repository.
- [The Coordinator role](../skills/coordinator.md): who runs the batch and accepts the role reports.
- [check-worktree-branch-name](../hooks/check-worktree-branch-name.md): the branch name check in a new worktree.
- [Git workflow](git-workflow.md): branches, commits, the PR body template and ticket closure.
- [Skill profiles](../getting-started/settings/skill-profiles.md): how to set the skill set of the project and of a role.
- [CLI](../reference/cli.md): every `harness` command and its flags.
