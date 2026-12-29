# block-dangerous-git

## 1. Name and localization
- **English name:** block-dangerous-git.sh
- **Translation / Essence:**

```text
Blocking of dangerous Git commands
```
## 2. Full description
This hook script (type `PreToolUse(Bash)`) blocks destructive Git commands. It intercepts commands that lose work: `git reset --hard`, `git clean -f`, `git branch -D`, `git checkout .`, `git restore .`, `git push --force`, `git stash drop`, and `git stash clear`. It also blocks `--no-verify` of `git commit` and `git push`. Such an operation needs an explicit request from the user. The script is adapted from "git-guardrails-claude-code", but it intentionally does not block an ordinary `git push` (protection of pushes to main branches is handled separately in `block-direct-master.sh`).

For `git push`, the hook blocks only an unconditional overwrite, in every spelling: `--force`, `-f` (also `-uf`), and a refspec with a plus sign (`+HEAD:<branch>`). `git push --force-with-lease` is allowed, because Git refuses it when the remote branch has commits that the agent has not seen. `coordinator.py` uses it as well when it refreshes a PR.

The main checkout and all worktrees share one stash stack, so `drop` and `clear` can delete the work of someone else. `git stash push`, `list`, `apply`, and `pop` are allowed: `pop` deletes an entry only after its changes are applied successfully.

With `--no-verify`, Git does not run the Git hooks of the project, so an error that they find would get into the commit or the remote branch. The hook blocks this option of `git commit` (also the short `-n` and a cluster such as `-anm`) and of `git push`. For `git push`, `-n` means a dry run, so it is allowed. The text `--no-verify` in a commit message (`-m`, `-F`) does not count as the option. For the same reason, the hook blocks a commit and a push with `git -c core.hooksPath=…` and with a `GIT_CONFIG_*=` assignment before the command: they would also turn off the [Git hooks of the session](block-direct-master.md).

The command is parsed as shell, not searched as raw text. Only a run of `git` is blocked: the command word, including inside `$(...)`, backticks, `sh -c`/`bash -c`, `eval`, and a heredoc body that is fed to a shell (`bash <<'EOF'`). Words that are passed to a shell on the same line through `|`, `<<<`, or `<(...)` (`echo "..." | sh`) are also parsed as a script. A mention of the same string in quotes, in an argument of another interpreter (`python -c "..."`), or in the body of a heredoc for a non-shell (`python - <<'EOF'`) is data, and the command passes. The hook passes a command that it cannot parse (for example, with an unclosed quote).

The hook finds the `git` subcommand after any global option (`-C <path>`, `-c <name>=<value>`, `--git-dir`, `--work-tree`, `--no-pager`, `-p` and the other options of `git --help`) and reads the options of the subcommand in any order and form: `git -C dir reset --hard`, `git clean -df`, `git clean --force`, `git branch --delete --force`, `git checkout -- .` are blocked. `git restore --staged .` only unstages and passes. A safe form passes as before: `git -C <path> branch -d`, `git -C <path> status`, `git clean -n`.

The message for `git branch -D` names the remedy: `harness branch-delete <repo> <branch>` deletes the local branch of a merged ticket itself, when the branch matches `branch_pattern`, no worktree has it checked out, and its tip is reachable from `refs/remotes/origin/*` or is the head commit of a merged PR/MR. A refusal of the command names the unmet condition. The hook itself stays strict and has no exceptions.

Known limitations: the hook does not see a command that another interpreter or a remote shell runs (`python -c "os.system(...)"`, `ssh host '...'`), nor the content of a file passed to a shell (`cat x | sh`, `bash script.sh`). Branch rules on the server give the final ban of an overwrite of a shared branch. Any word `sh`/`bash`/`zsh`/`dash`/`ksh`/`eval` on a line counts as a shell, so a rare command such as `grep bash <<EOF` with a dangerous string in the body is blocked.
## 3. Contracts
- **Input (Input/Brief):** The tool-call JSON through stdin; the command is in the field `tool_input.command`.
- **Output (Output/Report):** Returns code `0` if no dangerous patterns are found. Returns code `2` and a message in `stderr` with the matched pattern if the command is blocked. Through the [hook-response envelope](hook-response.md) the verdict gets `reason_code` `dangerous-git`, and for `git branch -D` it gets `branch-force-delete` with the FMEA entry `hook-branch-force-delete`: delete the merged branch with `harness branch-delete <repo> <branch>`, then retry. If Python 3.9+ is not found, the hook blocks any command with code `2`.
## Source

[block-dangerous-git.sh](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/block-dangerous-git.sh)
