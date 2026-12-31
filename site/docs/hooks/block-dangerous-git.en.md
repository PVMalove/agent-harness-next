# block-dangerous-git

## 1. Name and localization
- **English name:** block-dangerous-git
- **Translation / Essence:**

```text
Blocking of dangerous Git commands
```
## 2. Full description
This hook script (type `PreToolUse(Bash)`) blocks destructive Git commands. It intercepts commands that lose work: `git reset --hard`, `git clean -f`, `git branch -D`, `git checkout .`, `git restore .`, `git push --force`, `git stash drop`, and `git stash clear`. The table below gives the full list. It also blocks `--no-verify` of the commands that create or send commits. A person can [allow such an operation once](../concepts/hooks.md#approval). The script is adapted from "git-guardrails-claude-code", but it intentionally does not block an ordinary `git push` (protection of pushes to main branches is handled separately in [block-direct-master](block-direct-master.md)).

| Operation | Why it is blocked |
| --- | --- |
| `reset --hard`, `reset --merge`, `clean -f`, `checkout -f`, `switch -f`, `switch --discard-changes` | Erase uncommitted work |
| `checkout`, `restore`, and `rm -f` of the whole directory (`.`, `./`, `:/`, `*`, `..`) | Erase uncommitted work in all files at once |
| `worktree remove --force` | Deletes a worktree with its uncommitted work |
| `branch -D`, `update-ref -d` | Delete a branch or another ref without a check that its commits are merged |
| `stash drop`, `stash clear` | Delete entries of the stack that all worktrees share |
| `reflog delete`, `reflog expire`, `gc --prune=now`, `prune` | Delete the last way to get a commit back |
| `push --force`, `push --mirror` | Overwrite commits and branches of others on the server |
| `--no-verify` of `commit`, `push`, `merge`, `pull`, `rebase`, `am`, `cherry-pick`, `revert` | Skips the Git hooks of the project |
| `gh repo delete`, `glab repo delete` | Delete the repository |

Operations that Git can undo or that ordinary work needs are allowed: `merge --abort`, `checkout -- <file>`, `restore <file>`, `clean -n`, `reflog expire --dry-run`, `push --delete` of your own branch. The settings `-c clean.requireForce=false` and `-c gc.pruneExpire=now` count as the options `--force` and `--prune=now`. The list follows the rule catalogue of [cc-safety-net](https://github.com/kenryu42/cc-safety-net) (MIT) and is stored in `git_rules.py`.

For `git push`, the hook blocks only an unconditional overwrite, in every spelling: `--force`, `-f` (also `-uf`), and a refspec with a plus sign (`+HEAD:<branch>`). `git push --force-with-lease` is allowed, because Git refuses it when the remote branch has commits that the agent has not seen. `coordinator.py` uses it as well when it refreshes a PR.

The main checkout and all [worktrees](../concepts/worktrees.md) share one stash stack, so `drop` and `clear` can delete the work of someone else. `git stash push`, `list`, `apply`, and `pop` are allowed: `pop` deletes an entry only after its changes are applied successfully.

With `--no-verify`, Git does not run the Git hooks of the project, so an error that they find would get into the commit or the remote branch. The hook blocks this option of every command in the table and, for `git commit`, also the short `-n` and a cluster such as `-anm`. For `git push`, `-n` means a dry run, so it is allowed. The text `--no-verify` in a commit message (`-m`, `-F`) does not count as the option. For the same reason, the hook blocks these commands with `git -c core.hooksPath=…`, with an assignment of `GIT_CONFIG_COUNT`, `GIT_CONFIG_PARAMETERS`, `GIT_CONFIG_KEY_<n>`, or `GIT_CONFIG_VALUE_<n>`, and after `env -i`: they would also turn off the Git hooks of the session.

The command is parsed as shell by the parser that the other hooks use, not searched as raw text. A literal value of a variable is substituted: `G=reset; git $G --hard` is blocked. Only a run of `git` is blocked: the command word, including inside `$(...)`, backticks, `sh -c`/`bash -c`, `eval`, and a heredoc body that is fed to a shell (`bash <<'EOF'`). Text that `echo` or `printf` passes to a shell through `|`, `<<<`, or `<(...)` (`echo "..." | sh`) is also parsed as a script. The arguments of a script file (`bash run.sh -m '...'`) are data. A mention of the same string in quotes, in an argument of another interpreter (`python -c "..."`), or in the body of a heredoc for a non-shell (`python - <<'EOF'`) is data, and the command passes. The hook passes a command that it cannot parse (for example, with an unclosed quote).

The hook finds the `git` subcommand after any global option (`-C <path>`, `-c <name>=<value>`, `--git-dir`, `--work-tree`, `--no-pager`, `-p` and the other options of `git --help`) and reads the options of the subcommand in any order and form, abbreviations included (`--forc`): `git -C dir reset --hard`, `git clean -df`, `git clean --force`, `git branch --delete --force`, `git checkout -- .` are blocked. `git restore --staged .` only unstages and passes. A safe form passes as before: `git -C <path> branch -d`, `git -C <path> status`, `git clean -n`.

The message for `git branch -D` names the remedy: `harness branch-delete <repo> <branch>` deletes the local branch of a merged ticket itself, when the branch matches `branch_pattern`, no worktree has it checked out, and its tip is reachable from `refs/remotes/origin/*` or is the head commit of a merged PR/MR. A refusal of the command names the unmet condition. The hook itself stays strict and has no exceptions.

Known limitations: the hook does not see a command that another interpreter runs (`python -c "os.system(...)"`), nor the content of a file passed to a shell (`cat x | sh`, `bash script.sh`). Branch rules on the server give the final ban of an overwrite of a shared branch. The hook does not know a value that the command computes at run time, so `git $(cat x)` passes.
## 3. Contracts
- **Input (Input/Brief):** The tool-call JSON through stdin; the command is in the field `tool_input.command`.
- **Output (Output/Report):** Returns code `0` if no dangerous patterns are found. Returns code `2` and a message in `stderr` with the matched pattern if the command is blocked. Through the [hook core](hook-response.md) the verdict gets `reason_code` `dangerous-git`, and for `git branch -D` it gets `branch-force-delete` with the FMEA entry `hook-branch-force-delete`: delete the merged branch with `harness branch-delete <repo> <branch>`, then retry. If Python 3.9+ is not found, or an intact `git_rules.py`, `git_calls.py`, or `shell_parser.py` is missing, the hook blocks any command with code `2`.
## Source

[git_rules.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/git_rules.py)

## See also {#see-also}

- [block-direct-master](block-direct-master.md): how the branches `master`, `integration/*`, and `release/*` are protected.
- [call-guard](call-guard.md): what happens to the same commands inside a script.
- [Worktrees](../concepts/worktrees.md): why the stash stack is shared and how to remove a worktree without losing work.
- [Useful commands](../guides/commands.md): how to allow a stopped command with `harness allow`.
- [Hook policy and profiles](../reference/hooks.md): the other reason codes and the lifetimes of permissions.
