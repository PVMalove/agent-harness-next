# call-guard

## 1. Name and localization
- **English name:** call-guard (wrappers of git, gh, and glab)
- **Translation / Essence:**

```text
A check of the git, gh, and glab calls inside a script that an AI started.
```
## 2. Full description
The hook of an AI sees the command of the model, but not what the script it started does: `make release` can merge a PR or publish a release. So the directory `.claude/hooks/wrappers` with wrappers of `git`, `gh`, and `glab` comes first in the `PATH` of the session. A wrapper checks the call with the same rules as the hook and starts the real program only when the call is allowed.

| Program | What the wrapper stops |
| --- | --- |
| `gh`, `glab` | A merge of a PR/MR, the publication of a release, a change of the repository settings, a login and a logout (`gh auth login`), a PR/MR [without a passed QA](require-qa-gate.md), the signature of an assistant in a text |
| `git` | A `push` to a protected branch, an unconditional overwrite of a branch, `push --no-verify`, and a call with another `core.hooksPath` |

The [Git hooks](block-direct-master.md) check commits. The wrapper passes commands that change the working tree (`reset`, `checkout`, `stash`) on purpose: the tools of the project, such as pre-commit and lint-staged, run them too. In a foreign repository the calls of `git` are not checked.

**How the wrappers get into `PATH`.**
- In Claude Code, the `session-start` rule adds them: it writes the directory to `CLAUDE_ENV_FILE`, the environment of the session commands.
- A Codex, Gemini CLI, or Antigravity worker gets its `PATH` from its adapter.
- Start an ordinary session of any AI except Claude Code from the project directory with [`harness run codex`](../reference/cli.md) (`gemini`, `antigravity`, `grok`, `cursor`). A window of the Grok Build app that is already open does not get the new `PATH`, so close it first. The AI gets everything after its name: `harness run codex --model <model>`.

**When you need the call.** If a person allowed the command of the model, the wrapper passes the same call inside it. The permission works only in the session that got it and ends together with the command. If the command keeps running in the background, the permission lasts until the next command of this AI, but no longer than an hour. Gemini CLI, Antigravity, and Grok Build do not tell their commands the number of the session, so the wrapper can tell two of their sessions in one project apart only for workers. Nobody can be asked about a call of a script that nobody saw beforehand, so the answer suggests that the model runs this step as a separate command: the hook asks a person about that one. A person can also run the script in their own terminal, where the wrappers stop nothing.

**Boundary.** A wrapper does not see a program called by its full path, and aliases of `git` and `gh`. A login shell can reorder `PATH` (`path_helper` on macOS, `/etc/profile` on Debian). There are no wrappers on Windows, because programs are found there by the `.exe` extension. In all these cases the check of the model command, the Git hooks, and the branch rules on the server remain.
## 3. Contracts
- **Input (Input/Brief):** the name of the program and its arguments; the environment of the process and of its ancestors tells which AI calls.
- **Output (Output/Report):** when the call is allowed, the wrapper replaces itself with the real program, so the output and the exit code belong to that program. A refused call ends with code `126` and the reason in `stderr`; code `127` means that the program is not in `PATH`.
## Source

[call_guard.sh](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/call_guard.sh), [call_guard.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/call_guard.py), [session_start.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/session_start.py)

## See also {#see-also}

- [Hooks and profiles](../concepts/hooks.md): the layers of protection: the rules, the Git hooks, and the wrappers.
- [block-direct-master](block-direct-master.md): what the Git hooks check at a commit and a push.
- [block-dangerous-commands](block-dangerous-commands.md): which publications and server changes the hook itself stops.
- [Useful commands](../guides/commands.md): how to allow a command once.
- [Hook policy and profiles](../reference/hooks.md): how long a permission lasts inside a command.
