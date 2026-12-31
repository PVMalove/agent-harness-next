# require-qa-gate

## 1. Name and localization
- **English name:** require-qa-gate
- **Translation / Gist:**

```text
Blocking PR/MR creation without a successful QA pass
```
## 2. Full description
This `PreToolUse(Bash)` hook intercepts commands in the agent's bash terminal. Its main task is to block the `gh pr create` command (creating a pull request) or the `glab mr create` command and the `glab api` POST to `projects/<project-id>/merge_requests` (creating a merge request) if the agent has not first run a successful check, with the [`qa-gate`](../skills/qa-gate.md) skill, of the checkout whose branch is being published.

The hook analyzes its input (the bash command text from stdin). If the parsed command runs `gh pr create` or `glab mr create`, their alias `gh pr new`/`glab mr new`, or a `glab api` POST to `merge_requests`, the hook determines the checkout of the published branch and builds a hash of its state (the HEAD hash + the hash of the current changes). Then it checks that the marker file `.claude/.qa-gate/passed` exists in that checkout and that its content matches. The `qa-gate` skill creates this marker when it succeeds. If the marker is missing or its content does not match the computed state, the hook stops the execution with an error and a message that `qa-gate` must run. If the command does not create a PR/MR, or the check passed, the hook exits with code 0 and allows the command to run.

Instead of the marker, the hook accepts accepted QA evidence from the orchestration coordinator. It requests `qa evidence` from `.harness/orchestration/coordinator.py` of the main worktree, for the ticket from `issue-<N>` in the branch name and the `HEAD` of the checkout. The hook writes nothing to the ledger records. The CLI itself takes the ledger lock while it reads, so the call is limited to 60 seconds, and a busy or unavailable coordinator keeps the previous block. The evidence is accepted if the CLI confirmed the `accept` decision, the report is unchanged, and `candidate_commit` matches `HEAD`; the report must have `outcome: completed` and `result: pass` for every command in [`qa_gate_commands`](../getting-started/settings/project.md), and `git diff HEAD` must be empty. The report commands are compared literally with the `qa_gate_commands` lines: the QA lane runs the `verification_commands` of the dispatch, and if they differ from `qa_gate_commands`, the evidence is not accepted and the marker path remains. Failed, unaccepted, and `blocked` reports, a different SHA, a dirty tree, and a missing coordinator all keep the previous marker path, so [`/fast-implement`](../guides/fast-implement.md) and work outside orchestration do not change.

The branch comes from the arguments of the create command itself. Flags of other commands on the same line, for example `git commit -s`, do not count as a branch:
- `gh pr create`: `--head <branch>`, `--head=<branch>`, or the short `-H <branch>`, `-H<branch>`, `-H=<branch>` (including inside a flag group, `-dH <branch>`). The `owner:` prefix is dropped.
- `glab mr create`: `-s <branch>`, `-s<branch>`, `-s=<branch>`, `--source-branch <branch>`, `--source-branch=<branch>`, including inside a group of short flags (`-fs <branch>`). The glab flag `-H`/`--head` sets the repository (`OWNER/REPO`), not the branch, and is ignored.
- `glab api` with a POST to `projects/<project-id>/merge_requests` (an explicit `-X POST`/`--method POST`, or a `-f`/`-F` field without another method): the value of the field `source_branch=<branch>`; without that field the branch is unknown, and the call is blocked. Comments on `merge_requests/<n>/notes` and GET, PUT or other methods create no MR.
- Without a branch flag, the hook checks the deepest project checkout that contains the payload `cwd`, that is, the current branch.

Exactly one linked worktree must correspond to the branch found; otherwise the call is blocked.

The hook recognizes PR/MR creation on the parsed command, not on its text. Only a simple command that runs `gh pr create`/`gh pr new`, `glab mr create`/`glab mr new` or a `glab api` POST to `merge_requests` starts the check, also inside `bash -c`, `&&` chains, `$(…)` substitutions, and text passed to a shell (`echo … | bash`). The same text as an argument of `grep`, `rg` or `echo`, in a heredoc body a program reads as data, in a commit message or in the code of `python -c` does not start it. The hook passes a command with an unclosed quote: Bash itself does not run it. The merge ban in [block-pr-merge](block-pr-merge.md) does not affect this recognition. Ambiguous cases are also blocked: a command that creates PRs from several different branches, and a branch name that the command computes only at run time (`--head "$BRANCH"` without a known value). Any hook error gives exit code `2`, including a missing, incomplete, or syntactically broken `pr_commands.py` next to the hook.
## 3. Contracts
- **Input (Input/Brief):** The input stream (stdin) with the bash command and `cwd`. The current git repository state (HEAD and uncommitted changes) of the checkout of the published branch.
- **Output (Output/Report):** Exit code `0` (the command may run) or exit code `2` with an error message in `stderr` (the command is blocked).
## Source

[qa_gate_state.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/qa_gate_state.py), [pr_commands.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/pr_commands.py)

## See also {#see-also}

- [QA gate and Release Gate](../guides/qa-gate.md): how the QA gate differs from the Release Gate and which commands it runs.
- [The qa-gate skill](../skills/qa-gate.md): the skill that runs the check and writes the marker.
- [project.json](../getting-started/settings/project.md): the `qa_gate_commands` list.
- [record-qa-gate-pass](record-qa-gate-pass.md): how the marker is written.
- [Clean-room QA](../guides/orchestration/qa.md): where the QA evidence of the coordinator comes from.
- [/to-pull-requests](../skills/to-pull-requests.md): what happens after a passed QA.
