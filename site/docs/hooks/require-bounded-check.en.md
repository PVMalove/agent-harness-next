# require-bounded-check — bounded check output

## 1. Name and localization

- **Source hook:** [`require-bounded-check`](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/bounded_check.py)
- **Translation:** a requirement for bounded output of a full test run.

## 2. Full description

The `PreToolUse(Bash)` hook reads the command from the input JSON. If the project has no
`.harness/project.json`, the hook blocks nothing. If the config exists, the hook checks the commands from
[`qa_gate_commands`](../getting-started/settings/project.md), a full `pytest`, and a full `python -m unittest`. Such a run requires the
[`qa-gate/scripts/test_summary.py`](../skills/qa-gate.md) wrapper, which shortens and cleans the output before it enters the
session history. A command whose text contains `test_summary.py` passes.

These runs pass without the wrapper:

- **Output that the command itself bounds.** The run goes into a pipeline with `tail`, `head`, `wc`,
  `grep`, `rg`, `sed -n`, or `awk` with a condition (`make lint 2>&1 | tail -15`), or its stdout is
  redirected to a file (`make lint > lint.log 2>&1`). `tail -n +1`, `grep -v`, `sed` without `-n`, `tee`
  without a limiter after it, `/dev/stdout`, and a redirection of stderr alone do not bound the output. The
  hook checks every run of the command separately: `make lint | tail -5; make lint` is blocked. The limiter
  may also follow a loop, an `if`, or brackets with the run inside: `{ make lint; } | tail -15`.
- **A targeted run.** `pytest` that gets only test files (`*.py`) or `::` node IDs and no directory, and
  `unittest` with the full dotted path of the test. The value of an option (`--ignore`, `--deselect`,
  `--cov`, `--rootdir`) is not a target.
- **A command without a run.** `pytest --version`, `pytest --help`, the list of tests `pytest --co`, and
  `make -n`, which only prints the commands.

The hook starts Python in isolated mode (`-I`), so a module of the working directory that has the name of
a standard library module (`ast.py`, `json.py`) does not affect its decision.

Mentioning the name does not count as a run, also in `pip install pytest`, `uv add pytest`,
`pgrep -f pytest`, and `command -v pytest`. The shared shell parser `shell_parser.py` keeps argument
boundaries and parses simple commands, nested shells, and executable substitutions. The DoD text in
`gh issue create --body`, the `glab issue create` description, the `git commit` message, the arguments of
`echo`/`printf`, and the arguments of read commands do not count as a check run. Comments and the literal text of a
heredoc are also skipped. A real run through `bash -c`, `eval`, `timeout`, `find -exec`,
`$(...)`, backticks, process substitution, or a shell heredoc is blocked. The hook passes a command
with an unclosed quote, which Bash itself does not run, and interpreter code (`python -c "import pytest; pytest.main()"`).

The hook is a behavioral hook: in the `minimal` profile the [hook core](hook-response.md) lowers its
block to a warning.

## 3. Contract

- **Input:** A Bash command on stdin and the target project's `.harness/project.json`. Parsing needs
  Python 3.9+ and the neighboring `shell_parser.py`. If the config exists, a Python or module error gives exit code `2`, and the verdict names the reason `hook-check-crashed`, not `unbounded-check`.
- **Output:** Exit code `0` for an allowed call. For a full run without the wrapper: exit code `2` and a fix
  command in stderr.

## See also {#see-also}

- [The qa-gate skill](../skills/qa-gate.md): the skill with the `test_summary.py` wrapper.
- [Context Package](../concepts/context.md): why long output harms a session.
- [project.json](../getting-started/settings/project.md): where the hook takes `qa_gate_commands` from.
- [run-test](run-test.md): an isolated run of one test.
- [Hook policy and profiles](../reference/hooks.md): how the `minimal` profile changes the decision.
