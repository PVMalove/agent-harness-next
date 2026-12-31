# mark-qa-gate-passed

## 1. Name and localization
- **English name:** mark-qa-gate-passed
- **Translation / Gist:**

```text
Marking a successful QA gate pass
```
## 2. Full description
The `mark-qa-gate-passed` script is a hook that runs after a Bash tool command succeeds (`PostToolUse(Bash)`). Its main task is to record that the current state of the worktree has passed all quality checks (the QA gate).

The hook analyzes its input and checks whether the command that just ran is the last command in the [`qa_gate_commands`](../getting-started/settings/project.md) list (defined in the `.harness/project.json` configuration file). The hook looks for the configuration in order: in the checkout of the command, in the project root (`CLAUDE_PROJECT_DIR`), in the repository's main worktree. This way it finds the configuration in a linked worktree too, where the gitignored `.harness/` directory is absent. If it exists nowhere, the hook does nothing. The QA gate stops at the first failure, so a successful finish of the last command guarantees that all previous checks also passed.

Only a run of the whole last command counts as a match. Its simple commands must follow each other with the same separators, or a shell (`bash`, `sh`, `zsh`, `dash`, `ksh`, `powershell`, `pwsh`) must receive the whole command as a command string: `bash -lc '<command>'` or `-Command '<command>'`, as the [`qa-gate`](../skills/qa-gate.md) skill runs it. The command must not be preceded by `||`. Only `&&` may follow it. It must not run in the background. Otherwise a successful Bash call does not mean the command succeeded (`<command> || true`, `<command>; true`, `<command> | tail`). The marker is also not set in two other cases. In the first, the command only contains the text of the QA command, for example a narrower test selection `<command> test_one`. In the second, the command goes beyond the bash subset that the strict hooks lexer parses: a `$(...)` substitution, or an assignment before the program such as `FOO=1 <command>`.

On a match, the script builds a unique repository state identifier from the hash of the current commit (`HEAD`) and the hash of the uncommitted changes (`git diff HEAD`). It saves this string to the marker file `.claude/.qa-gate/passed`. Later, the [`require-qa-gate`](require-qa-gate.md) hook checks that this marker exists and matches the current state before a pull request is created.

Before the marker, the script appends the pass to the journal `.harness/.sandboxes/logs/qa-gate-passes.jsonl` of the main checkout when `.harness/.sandboxes` exists there. An entry holds only the time, the mode (`record` or `mark`), `HEAD` and the tree of the checkout's work as `git add -A` would stage it; the tree is built in a temporary copy of the index, so the checkout's index does not change. The console's «Коммиты» tab marks the "tests before commit" check of a commit with the same tree. A journal over 64 KiB is renamed to `qa-gate-passes.jsonl.1`, and a failed write does not change the script's result.

This hook works as a fallback: normally the `qa-gate` skill writes this marker itself through the [`record-qa-gate-pass.sh`](record-qa-gate-pass.md) script, because the skill runs in an isolated context. This hook covers the cases where the agent runs the QA gate commands directly through Bash calls in the main session.

The hook is wired only in `.claude/settings.local.json`, where `PostToolUse` fires only after a successful command. It is not wired in the other AIs: there the event after a command also comes when the command failed (see [install-and-update](install-and-update.md)).
## 3. Contracts
- **Input (Input/Brief):** JSON of the executed Bash call through `stdin`: the command and `cwd`.
- **Output (Output/Report):** On a successful check, the script creates or updates the marker file `.claude/.qa-gate/passed`. It contains a string with the current repository state in the format `<HEAD_hash>:<diff_hash>`. Exit code `0`. The hook is an accounting hook: in the [hook core](hook-response.md) its error gives a warning, not a block.
## Source

[qa_gate_state.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/qa_gate_state.py)

## See also {#see-also}

- [record-qa-gate-pass](record-qa-gate-pass.md): the main way: the skill writes the marker.
- [require-qa-gate](require-qa-gate.md): what is checked by the marker.
- [QA gate and Release Gate](../guides/qa-gate.md): the order of the local checks before a PR.
- [project.json](../getting-started/settings/project.md): the `qa_gate_commands` list.
