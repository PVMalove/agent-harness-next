# block-direct-master

## 1. Name and localization
- **English name:** block-direct-master (PreToolUse Hook), git_hook.py (Git hooks)
- **Translation / Essence:**

```text
Blocking of direct commits and pushes to protected branches (master, main, base_branch, integration/*, release/*) according to the "Zero Direct Commits" rule.
```
## 2. Full description
The agent does not commit or push directly to protected branches: `master`, `main`, the [`base_branch`](../getting-started/settings/project.md) of `.harness/project.json`, `integration/*`, and `release/*`. This is the "Zero Direct Commits" rule of `.harness/instructions/git-workflow.md`. Two layers check it.

**Git hooks are the main ban.** Git itself runs `git_hook.py` from the `.claude/hooks` directory of the project and tells it the branch and the target refs, so the way the command is written (a variable, `eval`, a script in a file) does not change the decision. Two ways lead to the hooks:
- a Claude Code session and its workers get `core.hooksPath`, the absolute path of `.claude/hooks`, from `env` in `.claude/settings.local.json`. The hooks run in every repository the command works in;
- the other AIs, scripts, and a person call them through the files in `.git/hooks` that `harness init` and [`harness update`](../guides/update.md) install ([Git hooks of the repository](install-and-update.md#git-hooks)).

What each hook checks:
- `pre-commit` and `pre-merge-commit` stop a commit to a protected branch. The exception is the first commit of the [grill docs](../skills/publish-epic.md) (`CONTEXT.md`, `CONTEXT-MAP.md`, `**/CONTEXT.md`, `docs/adr/**`, `**/docs/adr/**`) to an `integration/<name>` that is not on `origin` yet. `pre-commit` also looks for secrets in the commit ([protect-secrets](protect-secrets.md)).
- `reference-transaction` (Git 2.28+) checks every move of a protected branch, also through `cherry-pick`, `revert`, `am`, `merge --no-verify`, and `update-ref`. The branch may move only to a commit that it already contains or that is on the remote, so `git pull` and `git fetch origin master:master` work. If the local repository does not know yet that the commit is on the remote, the hook asks the remote itself before a refusal and waits up to 20 seconds for the answer. The exception for the grill docs is the same.
- `pre-push` stops a push that updates or deletes a protected branch. A push may create an `integration/<name>` or a `release/X.Y` that is absent on the remote. An AI cannot erase the work of others either: a push that drops a commit unknown to this repository from a branch is refused with the advice to run `git fetch`.
- `commit-msg` does not let the signature of an assistant into the commit message of an AI ([block-public-attribution](block-public-attribution.md)).
- If Git does not answer or does not show the content of the commit, or `.harness/project.json` cannot be read, an AI is refused.
- The hooks look for Python in `PATH`. On Windows they skip the `python3` stub of Microsoft Store, which runs nothing.
- After the check, the hook of the repository with the same name runs: from its `core.hooksPath` or from `.git/hooks`. The other Git hooks in `.claude/hooks`, for example `applypatch-msg`, `post-checkout`, and `prepare-commit-msg`, check nothing: they only pass the call to the hook of the repository, so that it works under the `core.hooksPath` of the harness too.
- The branches are checked in the project with all its worktrees and in another repository with an installed harness, unless it is a throwaway one. In a foreign repository only its own hook runs. [block-dangerous-git](block-dangerous-git.md) does not let an AI turn them off with `--no-verify`, `git -c core.hooksPath=…`, or `GIT_CONFIG_*`, and inside a script [the `git` wrapper](call-guard.md) does the same.

**Git asks a person in the terminal.** Instead of a refusal, a question appears: `Zero Direct Commits: коммит в защищённую ветку 'master'. Продолжить? [y/N]`. The answer "yes" holds for ten minutes for commits to this branch; a push gets its own question. The first commit of a new repository and the first push of a branch that is not on the remote yet pass without a question. Without a terminal (a button of an editor, a script) nobody can be asked, so Git stops the command and suggests repeating it in a terminal. On Windows, use PowerShell or cmd: the Git Bash window (mintty) may not show the question. A script that commits to a protected branch on purpose turns the hooks off for its own call: `git -c core.hooksPath=/dev/null commit …`.

**The `PreToolUse(Bash)` hook is the early answer.** `direct_commits.py` checks explicit `git commit` and `git push` calls before the command runs and names a clear reason.
1. The directory of a call is an earlier `cd` in the same command, then the `workdir` of the `exec_command` call, then the payload `cwd`, then the project root. The hook asks git for the branch with the same options `-C`, `--git-dir`, `--work-tree` as the call.
2. An earlier switch of the branch counts: `git checkout master && git commit -m x` is blocked from an issue branch, and `git checkout -b feature/issue-1-x && git commit -m x` is allowed from `master`.
3. A push with an explicit protected target ref is blocked from any branch, and so is a push with `--all`, `--branches`, `--mirror`, or `*` in a refspec. A push whose refspecs all name unprotected branches is allowed from a protected branch too. The exceptions for a new `integration/<name>`, `release/X.Y`, and the grill docs are the same as in the Git hooks; for the last one, the command must be a single plain `git commit` with a message.
4. A commit in a throwaway repository is allowed on any branch: the repository lies in the system temporary directory, has no remote, and does not belong to the project.
5. The hook passes a command with an unclosed quote, which Bash itself does not run, and a call whose checkout it cannot determine (`cd "$WT"`, `env -C`, interpreter code): the Git hooks decide.

**Boundary.** Git before version 2.28 does not call `reference-transaction`, so only `pre-commit`, `pre-merge-commit`, and `pre-push` protect there. A `post-index-change` hook of the project does not run in an agent session. If the project moves to another directory, `harness update` refreshes the path of the hooks, and `harness health` reports that the hooks are not connected. Local hooks stop a mistake of the agent. Branch protection on the GitHub or GitLab server gives the final ban of a direct push: the owner of the repository turns it on.
## 3. Contracts
- **Input (Input/Brief):** The JSON object of the Bash tool call, passed through standard input (`stdin`). The fields `tool_input.command`, `tool_input.workdir` (an optional `exec_command` parameter of Codex), and `cwd` are used. The environment variable `CLAUDE_PROJECT_DIR` (default `.`) sets the project root: the default working directory and the location of `.harness/project.json`.
- **Output (Output/Report):** Returns exit code `0` if no violations are found (allows the command to run). On an attempt to commit/push to a protected branch, or when the command or `workdir` of the payload is not a string, returns exit code `2` and prints the reason to the standard error stream (`stderr`), which stops the tool. A commit to a protected branch gets `reason_code` `direct-commit`; the other case gets `direct-commit-unresolved` with the FMEA entry `hook-direct-commit-unresolved`: run `git commit` or `git push` as a single plain command from the directory of the issue checkout, then retry. The Git hooks answer with code `1` and the line `Zero Direct Commits: …` in stderr: Git stops the commit or the push. With the variable `HARNESS_ONLY_CHECK=1`, a file of `.claude/hooks` only checks and does not run the hook of the repository.
## Source

[direct_commits.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/direct_commits.py), [git_hook.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/git_hook.py), [git_calls.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/git_calls.py), [shell_parser.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/shell_parser.py)

## See also {#see-also}

- [Git workflow](../agents/git-workflow.md): the branches, the task base, and the PR workflow.
- [project.json](../getting-started/settings/project.md): the `base_branch` and `branch_pattern` fields.
- [/publish-epic](../skills/publish-epic.md): who creates `integration/*` and commits the grill docs to it.
- [install-and-update](install-and-update.md): how the Git hooks are installed and what to do with your own `core.hooksPath`.
- [Releasing a version](../guides/release.md): where the `release/X.Y` branches come from.
