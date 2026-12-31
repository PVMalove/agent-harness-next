# check-branch-name

## 1. Name and localization
- **English name:** check-branch-name (PreToolUse Hook)
- **Translation / Essence:**

```text
Validation of the name of a new branch and a check that the linked task exists (the "Issue First" principle) before the branch is created.
```
## 2. Full description
The `check-branch-name` hook runs before the `Bash` tool is called (as a PreToolUse hook). Its main goal is to stop the agent from creating a branch that is not tied to an existing task in the [tracker](../agents/issue-tracker.md). It parses the command with the shared shell parser `shell_parser.py` and looks for a call of `git checkout` with `-b` or `-B`, or of `git switch` with `-c`, `-C`, `--create`, or `--force-create`, also after global git options (`git --no-pager checkout -b …`). If the command creates several branches, the hook checks each of them. It checks `git -C <path>` only if the path leads to the repository of the project or its worktree: another repository has its own branch names. It reads only the arguments of the git call itself: an option of the next command (`git checkout --ours a.py && grep -c x a.py`) and text in quotes or in a heredoc that no shell runs create no branch. If it finds such a call, the hook performs these steps:
1. Extracts the target branch name from the command.
2. Matches the branch name against the regular expression `branch_pattern`, which is read from the file [`.harness/project.json`](../getting-started/settings/project.md) (default `^feature/issue-[0-9]+-.+`). If the branch name does not match the pattern, the command is blocked. Exception: the release branch `release/X.Y` of line `X.Y` (`release/<number>.<number>`) is not an issue branch, so the hook allows it without `branch_pattern` and without a tracker lookup.
3. If the name complies with the rules, the first numeric identifier found in it (the task ID) is extracted.
4. In keeping with the "Issue First" principle, the hook passes the ID to `tracker_issue.py`. It determines the tracker and the project with the project tracker resolver (`.harness/health/project_tracker.py`): the `tracker` field from `.harness/project.json`, and without it the `origin` URL with its port and subgroups. The issue is requested with explicit addressing: `gh issue view <ID> -R <host>/<project>` or `glab issue view <ID> -R https://<host>/<project>`. For a local tracker, an unknown project path, without the `.harness/health` package, or without an installed `gh`/`glab`, the check is skipped.
5. On a refusal, the hook aborts the command and names the reason: the issue is not found (create it through `gh issue create`/`glab issue create`, [`/to-tickets`](../skills/to-tickets.md), or [`/publish-epic`](../skills/publish-epic.md)), issues are disabled in the project, the CLI is not authorized on the tracker host, or the project is unavailable.
## 3. Contracts
- **Input (Input/Brief):** The JSON of the `Bash` tool call through stdin; the hook reads the field `tool_input.command`.
- **Output (Output/Report):** If the check succeeds, code `0` (permission to run). If the branching convention is violated or the task could not be confirmed (not found, issues disabled, no authorization, project unavailable, the CLI did not answer within 10 s or exited with an unrecognized error), a diagnostic message with the reason in `stderr` and return code `2` (execution is blocked). If Python 3.9+ is not found, or the neighboring `shell_parser.py` is missing or truncated, the hook also returns code `2`. The hook passes a command that the parser cannot read (an unclosed quote).
## Source

[branch_names.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/branch_names.py), [tracker_issue.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/tracker_issue.py)

## See also {#see-also}

- [project.json](../getting-started/settings/project.md): the `branch_pattern` and `tracker` fields.
- [Issue tracker](../agents/issue-tracker.md): how to create an issue in GitHub, GitLab, or the local tracker.
- [/to-tickets](../skills/to-tickets.md): how to get tickets with the numbers you need.
- [Git workflow](../agents/git-workflow.md): which branch an issue branch starts from.
- [check-worktree-branch-name](check-worktree-branch-name.md): the same check for `EnterWorktree`.
