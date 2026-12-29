# block-direct-master

## 1. Name and localization
- **English name:** block-direct-master.sh (PreToolUse Hook), git_hook.py (Git hooks)
- **Translation / Essence:**

```text
Blocking of direct commits and pushes to protected branches (master, main, base_branch, integration/*, release/*) according to the "Zero Direct Commits" rule.
```
## 2. Full description
The agent does not commit or push directly to protected branches: `master`, `main`, the `base_branch` of `.harness/project.json`, `integration/*`, and `release/*`. This is the "Zero Direct Commits" rule of `.harness/instructions/git-workflow.md`. Two layers check it.

**Git hooks of the session are the main ban.** The settings of Claude Code (`env` in `.claude/settings.local.json`) pass `core.hooksPath` to every command of the agent: the absolute path of the `.claude/hooks` directory of the project, which `harness init` or `harness update` writes. So Git itself runs `git_hook.py` from this directory, whatever repository the command works in. Git tells it the branch and the target refs, and the way the command is written (a variable, `eval`, a script in a file) does not change the decision.
- `pre-commit` and `pre-merge-commit` refuse a commit to a protected branch. The exception is the first commit of the grill docs (`CONTEXT.md`, `CONTEXT-MAP.md`, `**/CONTEXT.md`, `docs/adr/**`, `**/docs/adr/**`) to an `integration/<name>` that is not on `origin` yet.
- `reference-transaction` (Git 2.28+) checks every move of a protected branch, also through `cherry-pick`, `revert`, `am`, `merge --no-verify`, and `update-ref`. The branch may move only to a commit that it already contains or that is on the remote, so `git pull` works. The exception for the grill docs is the same.
- `pre-push` refuses a push that updates or deletes a protected branch. A push may create an `integration/<name>` or a `release/X.Y` that is absent on the remote.
- If Git does not answer or `.harness/project.json` cannot be read, a commit and a push are refused.
- After the check, the hook of the repository with the same name runs: from its `core.hooksPath` or from `.git/hooks`.
- The branches are checked in the project with all its worktrees and in another repository with an installed harness, unless it is a throwaway one. In a foreign repository only its own hook runs, and these hooks do not touch the commands of a person outside the session. [block-dangerous-git](block-dangerous-git.md) forbids turning them off with `--no-verify`, `git -c core.hooksPath=…`, or `GIT_CONFIG_*`.

**The `PreToolUse(Bash)` hook is the early answer.** `direct_commits.py` checks explicit `git commit` and `git push` calls before the command runs and names a clear reason. In Codex, Gemini, and Antigravity, where the harness does not pass `core.hooksPath` to commands, it is the only local check.
1. The directory of a call is an earlier `cd` in the same command, then the `workdir` of the `exec_command` call, then the payload `cwd`, then the project root. The hook asks git for the branch with the same options `-C`, `--git-dir`, `--work-tree` as the call.
2. An earlier switch of the branch counts: `git checkout master && git commit -m x` is blocked from an issue branch, and `git checkout -b feature/issue-1-x && git commit -m x` is allowed from `master`.
3. A push with an explicit protected target ref is blocked from any branch, and so is a push with `--all`, `--branches`, `--mirror`, or `*` in a refspec. A push whose refspecs all name unprotected branches is allowed from a protected branch too. The exceptions for a new `integration/<name>`, `release/X.Y`, and the grill docs are the same as in the Git hooks; for the last one, the command must be a single plain `git commit` with a message.
4. A commit in a throwaway repository is allowed on any branch: the repository lies in the system temporary directory, has no remote, and does not belong to the project.
5. The hook passes a command that it cannot parse and a call whose checkout it cannot determine (`cd "$WT"`, `env -C`, interpreter code): in Claude Code, the Git hooks decide.

**Boundary.** Git before version 2.28 does not call `reference-transaction`, so only `pre-commit`, `pre-merge-commit`, and `pre-push` protect there. A `post-index-change` hook of the project does not run in an agent session. If the project moves to another directory, `harness update` refreshes the path of the hooks, and `harness health` reports that the hooks are not connected. Local hooks stop a mistake of the agent. Branch protection on the GitHub or GitLab server gives the final ban of a direct push: the owner of the repository turns it on.
## 3. Contracts
- **Input (Input/Brief):** The JSON object of the Bash tool call, passed through standard input (`stdin`). The fields `tool_input.command`, `tool_input.workdir` (an optional `exec_command` parameter of the second runtime), and `cwd` are used. The environment variable `CLAUDE_PROJECT_DIR` (default `.`) sets the project root: the default working directory and the location of `.harness/project.json`.
- **Output (Output/Report):** Returns exit code `0` if no violations are found (allows the command to run). On an attempt to commit/push to a protected branch, or when the command or `workdir` of the payload is not a string, returns exit code `2` and prints the reason to the standard error stream (`stderr`), which stops the tool. A commit to a protected branch gets `reason_code` `direct-commit`; the other case gets `direct-commit-unresolved` with the FMEA entry `hook-direct-commit-unresolved`: run `git commit` or `git push` as a single plain command from the directory of the issue checkout, then retry. The Git hooks answer with code `1` and the line `Zero Direct Commits: …` in stderr: Git stops the commit or the push.
## Source

[block-direct-master.sh](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/block-direct-master.sh), [direct_commits.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/direct_commits.py), [git_hook.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/git_hook.py), [pr_commands.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/pr_commands.py)
