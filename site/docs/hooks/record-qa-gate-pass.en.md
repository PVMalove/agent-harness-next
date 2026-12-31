# record-qa-gate-pass

## 1. Name and localization
- **English name:** record-qa-gate-pass
- **Translation / Gist:**

```text
Recording a successful QA Gate pass
```
## 2. Full description
The [`qa-gate`](../skills/qa-gate.md) skill calls the `record-qa-gate-pass.sh` script directly (see `SKILL.md`) as its last step, right after all commands from [`qa_gate_commands`](../getting-started/settings/project.md) succeed. The skill runs in an isolated (forked) context and cannot rely on the [`mark-qa-gate-passed`](mark-qa-gate-passed.md) hook (PostToolUse) firing reliably for tool calls inside that fork. So the skill writes the marker of a successful test pass itself. The `qa-gate` and [`to-pull-requests`](../skills/to-pull-requests.md) skills take the script path from `CLAUDE_PROJECT_DIR`. If the variable is not set (for example, in Codex), they take it from the main worktree: the first entry of `git worktree list --porcelain` where `.claude/hooks/` is installed.

The `to-pull-requests` skill calls the same script from the PR branch checkout after `coordinator.py qa evidence` has confirmed the current SHA. The script writes the coordinator's accepted QA evidence to the marker without a repeated QA-gate run.

The script computes the current project state from the hash of the last commit (`git rev-parse HEAD`) and the hash of the current uncommitted changes (`git diff HEAD | git hash-object --stdin`). It writes the resulting composite state hash to the file `.claude/.qa-gate/passed`. This confirms that the current code state passed the quality check.

Before the marker, the script appends the pass to the journal `.harness/.sandboxes/logs/qa-gate-passes.jsonl` of the main checkout when `.harness/.sandboxes` exists there. An entry holds only the time, the mode (`record` or `mark`), `HEAD` and the tree of the checkout's work as `git add -A` would stage it; the tree is built in a temporary copy of the index, so the checkout's index does not change. The console's «Коммиты» tab marks the "tests before commit" check of a commit with the same tree. A journal over 64 KiB is renamed to `qa-gate-passes.jsonl.1`, and a failed write does not change the script's result.
## 3. Contracts
- **Input (Input/Brief):** The optional environment variable `CLAUDE_PROJECT_DIR` (default: the current directory `.`), which points to the project root directory. The current working directory selects the checkout for which the marker is written, so run the script from the checkout of the tested branch or the PR branch.
- **Output (Output/Report):** Creation or update of the marker file `.claude/.qa-gate/passed`, which contains a string of the form `<HEAD_hash>:<diff_hash>`. If the state cannot be computed, the script exits with code `2`.
## Source

[record-qa-gate-pass.sh](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/record-qa-gate-pass.sh)

## See also {#see-also}

- [The qa-gate skill](../skills/qa-gate.md): the skill that calls this script.
- [require-qa-gate](require-qa-gate.md): who reads the marker before a PR is created.
- [mark-qa-gate-passed](mark-qa-gate-passed.md): the fallback way to write the marker in Claude Code.
- [/to-pull-requests](../skills/to-pull-requests.md): when the marker is written from the QA evidence of the coordinator.
- [QA gate and Release Gate](../guides/qa-gate.md): the order of the local checks before a PR.
