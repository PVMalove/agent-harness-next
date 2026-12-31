# check-edited-file

## 1. Name and localization
- **English name:** check-edited-file (PostToolUse Hook)
- **Translation / Gist:**

```text
A check of a file right after an edit: the model sees a syntax error and conflict markers before the commit, not in CI.
```
## 2. Full description
After an edit and after a command that wrote files, the hook reads the changed files of the project. When a file does not parse, the model learns the line and the reason at once. The remark refuses nothing, because the edit may be unfinished and a test may need the error.

| Files | How the hook checks them |
| --- | --- |
| Python, JSON, TOML, YAML, XML, and .NET project files | with Python libraries, without running the code |
| `.sh`, `.bash` | `bash -O extglob -n`: the patterns `!(a\|b)` are not an error |
| `.js`, `.mjs`, `.cjs` | `node --check` |
| `.go`, `.php`, `.rb` | `gofmt -e`, `php -l`, `ruby -c` |
| Any text file except `.md`, `.rst`, and `.patch` | looks for merge conflict markers |

**The hook does not run the code of the project** or its commands. It takes the program of a language only from `PATH`, but not from the directory of the project and not from a temporary directory, because the hook itself works outside the sandbox of the AI.

**The hook says nothing when there may be no error:**

- the file did not parse in the last commit either;
- it is a Jinja, Helm, or ERB template;
- a merge, a rebase, a cherry-pick, or a revert is in progress;
- the project uses a newer Python than the one that runs the hook;
- the language has no program or library here, and only the bundler of the project parses a file with JSX. The hook looks for the `yaml` library in Python itself, not in the virtual environment of the project, because the AI can rewrite that environment.

The hook does not read a file larger than 512 KB, and it checks at most ten files after one action.

The check works in the `standard` and `strict` profiles. It finds only parse errors, so the [`qa_gate_commands`](../getting-started/settings/project.md) still check types, style, and tests.
## 3. Contracts
- **Input (Input/Brief):** The JSON of the `PostToolUse` event through stdin (`AfterTool` in Gemini CLI, `postToolUse` in the Grok Build app): an edit of a file, a patch, or a shell command.
- **Output (Output/Report):** code `0`. A file with an error gives the verdict `warn` with the `reason_code` `edited-file-broken`, and the model gets the name of the file, the line, and the reason together with the result of the action.
## Source

[edited_files.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/edited_files.py)

## See also {#see-also}

- [QA gate and Release Gate](../guides/qa-gate.md): the full check of types, style, and tests.
- [session-context](session-context.md): how the open errors return to the model after a compaction of the context.
- [Hook policy and profiles](../reference/hooks.md): in which profiles the check works.
