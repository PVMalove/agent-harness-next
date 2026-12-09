# Parallel work: git worktrees

This guide covers user-managed parallel worktrees and the environment of a worker checkout. The
coordinator protocol is in `.harness/orchestration/playbook.md`.

For running more than one feature branch at once without one session's dirty working tree stepping on another's, use Claude Code's native `EnterWorktree` / `ExitWorktree` tools — not manual `git worktree add` + a separate terminal multiplexer. Where `tmux` is installed, `EnterWorktree` attaches a `tmux` session to the worktree automatically and `ExitWorktree` manages its lifecycle (`keep` leaves it running, `remove` kills it) — nothing to configure either way. Where it isn't (e.g. no `tmux`/no full Linux distro under WSL), `EnterWorktree` still gives the same isolation without it.

## When to use it

Only when explicitly asked — by the developer directly, or by this doc. Don't reach for a worktree on a normal single-branch task; the regular issue-branch + PR flow in [git-workflow.md](./git-workflow.md) covers that. Use a worktree when the developer wants to work on (or have an agent work on) more than one ticket in parallel, so each gets its own working directory and branch instead of sharing one.

For a subagent spawned via the `Agent` tool to work on an independent ticket in parallel, pass `isolation: "worktree"` on that call instead of manually creating one — same underlying mechanism, scoped to that subagent.

## Conventions

- **Branch naming still applies.** `EnterWorktree`'s `name` parameter drives the new branch name, but it is not copied verbatim: the runtime has been observed to prefix it and to replace `/`, turning `feature/issue-366-checkout-quote` into `worktree-feature+issue-366-checkout-quote` — which does not satisfy `branch_pattern` in `.harness/project.json` (see [git-workflow.md](./git-workflow.md#2-workflow-sequence)). Check the branch the tool actually created and rename it before committing anything. Don't let it default to a random name for ticket work.
- **Worktree rules are a runtime rule.** [.claude/rules/worktree-conventions.md](../../.claude/rules/worktree-conventions.md) (source `harness/project/rules/worktree-conventions.md`) holds the mandatory worktree rules: a session that only provisions a worktree for someone else does not enter it, git inside a worktree session runs as plain single commands from the worktree directory, write access to `.git/worktrees/<name>` is opened before the first commit, never change tool configuration to make a worktree behave, and everything else in [git-workflow.md](./git-workflow.md) still applies inside a worktree.
- **Git inside a worktree session.** Claude Code refuses a git command in an isolated worktree session when it cannot prove the command stays in that worktree ("names git in a form too complex", "redirects git to the shared checkout via -C"). Write each git step as its own call: `git add <paths>`, then `git commit -m "<message>"`, then `git push origin <branch>`, all from the worktree directory. Inspect another checkout from a coordinator session in the main checkout, never from inside the worktree. Claude Code loads it automatically; Codex reads it through the Runtime section of `AGENTS.md`.
- **Base ref**: a fresh worktree for a child ticket branches from the epic's recorded `origin/<integration-branch>`; an epic-less task uses `origin/<base_branch>` from `.harness/project.json`. Use the current local `HEAD` only when the task specifically requires it (`worktree.baseRef` setting).
- **Cleanup**: once a ticket in a worktree is done and its PR is merged (or the ticket is abandoned), exit with `ExitWorktree`. Use `remove` for a finished/abandoned ticket, `keep` only if the developer wants to return to it later. Don't leave worktrees accumulating under `.claude/worktrees/`.
- **Managed harness worktrees**: create coordinator and CLI-owned issue checkouts under the main checkout's `.harness/.sandboxes/worktrees/`. Preview stale clean worktrees with `harness cleanup <repo> --mode hard`; `--apply --confirm HARD` removes eligible directories and their local branches. Worktrees on `integration/*` branches and clean detached-HEAD worktrees (e.g. for code review) qualify too once their commits are on `origin`; detached worktrees have no branch to delete. Ledger-referenced, dirty, current, and unpushed worktrees stay in place. Remote branches stay in place.

## User worktree skill profile

When the project's skill profile configuration sets `interactive`, the main checkout's discovery links point at
that profile. A user worktree gets the same profile only through
`harness worktree-skills <repo> <worktree>`; nothing runs it at SessionStart.

- The worktree must be registered in `git worktree list` of `<repo>`; otherwise the command refuses.
- The command points `.claude/skills` and `.agents/skills` at `<repo>/.harness/skill-profiles/<interactive>`.
  It sets `skip-worktree` on a tracked link and creates a missing link only when Git ignores the path, so
  `git status` stays clean. A repeated run changes nothing.
- Before a rebase or a checkout that changes these links, run `harness worktree-skills <repo> <worktree> --clear`.
  It restores the original link targets and index flags recorded in the worktree's git directory.
- Without `interactive`, the command reports it, exits with code 0, and leaves the links unchanged.
- The profile narrows the startup context, not access: an agent can still read any `SKILL.md`.

## Coordinator issue worktree

The coordinator (`/implement`) owns the procedure for the issue worktree: `worktree create`,
`harness worktree-venv`, session write access, auto-gc, recovery after a partial failure and the
choice of the worker checkout. Read `.harness/skills/implement/references/issue-worktree.md`
(installed with `engineering-suite`).

## Worker checkout environment

A worker prepares the issue worktree without touching the main checkout's environment:

- **Python checks** (`make lint` and the brief's pytest commands): the coordinator runs `harness worktree-venv <repo> <worktree>` once. A worktree checkout, rebase or merge gives `pyproject.toml` and `uv.lock` a new mtime without changing them; never re-sync the linked venv for that, and never shift file mtimes to hide it.
- **Browser e2e (Playwright):** under the sandbox the home cache (`~/.cache/ms-playwright`) is read-only, so `playwright install` fails there. Set `PLAYWRIGHT_BROWSERS_PATH` to the main checkout's `.harness/.sandboxes/cache/ms-playwright`; for `npm ci`, `~/.npm` is read-only too, so pass `npm_config_cache=<main>/.harness/.sandboxes/cache/npm`. Build the frontend before every e2e run: a spec on an older build reports old failures.
- **Network for a first install:** `registry.npmjs.org` for `npm ci`; `cdn.playwright.dev` and `storage.googleapis.com` (Chrome for Testing) for Chromium. Add them to the sandbox's allowed domains for that command. Without them, the worker reports the e2e check as `not_run` and names the blocked host.
