# protect-files

## 1. Name and localization
- **English name:** protect-files (PreToolUse Hook)
- **Translation / Gist:**

```text
Protection of the files that Git cannot restore: a command does not change files outside the project and does not delete the checkout, .git, or a worktree of another task.
```
## 2. Full description
A critical `PreToolUse(Bash)` hook. Git restores only what a commit of this repository contains. After a deletion, there is no other copy of the personal files in the home directory, the files of other projects, and uncommitted work. So the hook stops such a command before it runs. A person can [allow it once](hook-response.md).

| Reason | What the hook stops | Examples |
| --- | --- | --- |
| `outside-workspace` | A write, a deletion, or a change of permissions outside the project, also on a server | `rm -rf ~/Documents`, `echo … >> ~/.bashrc`, `dd of=/dev/sda`, `ssh prod 'rm -rf /srv/app'`, `rsync --delete docs/ prod:/srv/www/` |
| `project-loss` | A deletion of the checkout or of a linked worktree, and any edit of the service files of `.git` | `rm -rf .`, `find . -delete`, `rm -rf .git`, `rm -rf .harness/.sandboxes/worktrees/<name>` |

The agent changes these files without a question:

- the files of the project and of the checkout where the command runs;
- the contents of temporary directories: `$TMPDIR`, `/tmp`, `/var/tmp`, `/dev/shm`;
- caches in the home directory, that is, paths with the word `cache`;
- `.harness/.sandboxes/` of the main checkout, except the worktrees of other tasks, and the memory of the AI itself;
- in `.git`, an abandoned `*.lock`, a message draft (`COMMIT_EDITMSG`), and the `info/` directory.

The hook does not limit a read outside the project: `cat ~/.bashrc` passes, and [protect-secrets](protect-secrets.md) watches the keys. `git worktree remove` deletes a worktree: Git refuses when the worktree still has uncommitted work.

**How the hook finds the files.** It parses the command with the same parser as the other hooks and finds what each program does with each file. The table `PROGRAMS` in `file_effects.py` describes `rm`, `mv`, `cp`, `ln`, `tee`, `sed -i`, `chmod`, `tar`, `curl -o`, `rsync`, `dd`, and PowerShell commands such as `Remove-Item` and `Set-Content`. The hook takes into account the redirections `>` and `>>`, a `cd`, `find -delete`, `find -exec`, and `find | xargs rm`, symbolic links, and variables with a known value. If the variable in `rm -rf "$DIR/"*` is not set, the command would delete the root of the disk, so the hook stops it, and `rm -rf "${DIR:?}/"*` passes.

Known limitations:

- The hook does not see a path that is known only at run time (`rm "$(cat list)"`) and the files that a script changes (`python clean.py`). In this case, the sandbox of the AI forbids a write outside the project, if the sandbox is on.
- An MCP server can work on another machine, so the hook stops its call only when the project or the whole home directory would be lost.
- The files of a container (`docker exec web rm …`) are not on this machine, and the hook does not check them.
- [block-scratch-outside-docs-tasks](block-scratch-outside-docs-tasks.md) checks the files that the agent writes with a tool (`Write`, `Edit`, `apply_patch`).
## 3. Contracts
- **Input (Input/Brief):** The JSON of the tool call through stdin: the command is in `tool_input.command`, its directory is in `cwd`.
- **Output (Output/Report):** code `0` when the command does not touch files of others. Otherwise code `2`, the `reason_code` `outside-workspace` or `project-loss`, and a message in `stderr` with the path and a safe option. The [hook core](hook-response.md) page describes how each AI gets this answer.
## Source

[protect_files.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/protect_files.py), [file_effects.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/file_effects.py), [checkouts.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/checkouts.py)
