# require-bounded-check.sh — bounded check output

## 1. Name and localization

- **Source hook:** [`harness/project/hooks/require-bounded-check.sh`](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/require-bounded-check.sh)
- **Translation:** a requirement for bounded output of a full test run.

## 2. Full description

The `PreToolUse(Bash)` hook reads the command from the input JSON. If the project has no
`.harness/project.json`, the hook blocks nothing. If the config exists, the hook checks the commands from
`qa_gate_commands`, a full `pytest`, and a full `python -m unittest`. Such a run requires the
`qa-gate/scripts/test_summary.py` wrapper, which shortens and cleans the output before it enters the
session history. A command whose text contains `test_summary.py` passes.

These runs pass without the wrapper:

- **Output that the command itself bounds.** The run goes into a pipeline with `tail`, `head`, `wc`,
  `grep`, or `rg` (`make lint 2>&1 | tail -15`), or its stdout is redirected to a file
  (`make lint > lint.log 2>&1`). `tail -n +1`, `grep -v`, `tee` without a limiter after it,
  `/dev/stdout`, and a redirection of stderr alone do not bound the output. The hook checks every run of
  the command separately: `make lint | tail -5; make lint` is blocked. A comment, `time`, `$(…)`, and
  `${…}` next to such a run do not matter; inside a loop, an `if`, and `{ …; }` the hook does not see the limit.
- **A targeted run.** `pytest` that gets only test files (`*.py`) or `::` node IDs and no directory, and
  `unittest` with the full dotted path of the test. The value of an option (`--ignore`, `--deselect`,
  `--cov`, `--rootdir`) is not a target.
- **Help.** `pytest --version` and `pytest --help`.

The hook starts Python in isolated mode (`-I`), so a module of the working directory that has the name of
a standard library module (`ast.py`, `json.py`) does not affect its decision.

Mentioning the name does not count as a run, also in `pip install pytest`, `uv add pytest`,
`pgrep -f pytest`, and `command -v pytest`. The shared shell parser `pr_commands.py` keeps argument
boundaries and parses simple commands, nested shells, and executable substitutions. The DoD text in
`gh issue create --body`, the `glab issue create` description, the `git commit` message, the arguments of
`echo`/`printf`, and the arguments of read commands do not count as a check run. Comments and the literal text of a
heredoc are also skipped. A real run through `bash -c`, `eval`, `timeout`, `find -exec`,
`$(...)`, backticks, process substitution, or a shell heredoc is blocked. Unparseable
executable text and interpreter code are checked conservatively by substring; `import pytest` does not
count as a run, and `pytest.main` does.

The hook is a behavioral hook: in the `minimal` profile the [hook-response envelope](hook-response.md) lowers its
block to a warning.

## 3. Contract

- **Input:** A Bash command on stdin and the target project's `.harness/project.json`. Parsing needs
  Python 3.10+ and the neighboring `pr_commands.py`. If the config exists, a Python or module error gives exit code `2`, and the verdict names the reason `hook-check-crashed`, not `unbounded-check`.
- **Output:** Exit code `0` for an allowed call. For a full run without the wrapper: exit code `2` and a fix
  command in stderr.
