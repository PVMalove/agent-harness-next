#!/bin/bash
# PreToolUse(Bash): blocks an unbounded full test/quality-gate run — one of the project's own
# qa_gate_commands (.harness/project.json), or a full-suite pytest/unittest invocation with no
# node-id/specific test — unless it already goes through the bounded-output wrapper
# (skills/first-party/engineering/qa-gate/scripts/test_summary.py), which redacts and truncates output
# instead of dumping a raw multi-thousand-line run into the transcript. A run whose output the command
# itself bounds (`| tail`, `| head`, `| grep`, `| wc`, or stdout redirected to a file) is allowed, and
# so is a point run: pytest with test files (`*.py`) or node-ids ("::") and no directory, a
# fully-qualified unittest test path, `--version`/`--help`.
# The shared shell parser keeps argv boundaries: literal text arguments, comments and inert
# heredoc bodies do not fire; executable substitutions and nested shell commands still do.
# Absent .harness/project.json this hook is inactive, so it never fires on an unharnessed project.
# Verdict envelope (hook-envelope.sh, then hook_response.py): reruns this script, answers with the
# JSON verdict and the exit code of the hook policy. Without Python or the helpers the script below
# decides alone.
[ -f "$(dirname "$0")/hook-envelope.sh" ] && . "$(dirname "$0")/hook-envelope.sh" require-bounded-check
INPUT=$(cat)

PROJECT_DIR="${CLAUDE_PROJECT_DIR:-.}"
PROJECT_JSON="$PROJECT_DIR/.harness/project.json"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
[ -f "$PROJECT_JSON" ] || exit 0

PY="$(command -v python3 || command -v python)"
if [ -z "$PY" ]; then
  echo "Невозможно проверить ограниченный прогон проверок: Python 3.10+ не найден." >&2
  exit 2
fi

# The verdict takes its reason from the first characters of stderr, so a traceback comes after it.
CRASH="$(printf '%s' "$INPUT" | PROJECT_JSON="$PROJECT_JSON" HOOK_DIR="$SCRIPT_DIR" "$PY" -I -X utf8 -c '
import json
import os
import re
import shlex
import sys

# Share the shell parser with the other project hooks; do not write runtime bytecode.
sys.dont_write_bytecode = True
sys.path.insert(0, os.environ["HOOK_DIR"])
import pr_commands
if getattr(pr_commands, "MODULE_COMPLETE", False) is not True:
    raise ImportError("pr_commands.py is truncated")

PYTHON = re.compile(r"python[0-9.]*")
# In interpreter code: a run (`pytest.main`, a `pytest` argument), not `import pytest`.
PYTEST = re.compile(
    r"(?<![A-Za-z0-9_.])(?<!import )(?<!from )pytest(?:\.main(?![A-Za-z0-9_])|(?![A-Za-z0-9_.]))"
)
UNITTEST = re.compile(r"(?<![A-Za-z0-9_])python[0-9.]*\s+-m\s+unittest(?![A-Za-z0-9_])")
UNITTEST_TEST = re.compile(
    r"unittest\s+[A-Za-z0-9_.]+\.[A-Za-z0-9_]+\.[A-Za-z0-9_]+\.[A-Za-z0-9_]+"
)

# Programs that leave a bounded part of their input when they end or continue a pipeline.
LIMITERS = {"egrep", "fgrep", "grep", "head", "rg", "tail", "wc"}
# Every line passes: `tail -n +1`, `grep -v`.
UNLIMITED = {
    "tail": re.compile(r"(?:-[nc]|--(?:lines|bytes)=)?\+.*"),
    "grep": re.compile(r"-[A-Za-z]*v[A-Za-z]*|--invert-match"),
}
STDOUT_REDIRECTS = {">", ">>", ">|", "&>", "&>>"}
# pytest options whose value is the next word and may look like a test path.
VALUE_OPTIONS = {
    "--deselect", "--ignore", "--ignore-glob", "--config-file", "-c", "-k", "-m", "-o", "-p", "-W",
    "--basetemp", "--confcutdir", "--cov", "--cov-config", "--cov-report", "--junitxml", "--rootdir",
}
# Programs and subcommands that take the name of a program as text and do not run it.
NAMING = {
    ("command", "-v"), ("command", "-V"), ("pgrep",), ("pip",), ("pip3",), ("pkill",),
    ("poetry", "add"), ("type",), ("uv", "add"), ("uv", "pip"), ("uv", "remove"), ("whereis",),
    ("which",),
}
INFORMATION = {"--help", "--version", "-V", "-h"}


def limits(argv):
    name = pr_commands.program(argv[0])
    every = UNLIMITED.get("tail" if name == "tail" else "grep")
    return name in LIMITERS and not any(every.fullmatch(word) for word in argv[1:])


def bounded(steps, index):
    """The command itself bounds the output of a step: a limiter follows it or stdout is a file."""
    if not steps[index].argv:
        return True
    for position in range(index, len(steps)):
        step = steps[position]
        if position > index:
            if step.link.strip() not in ("|", "|&"):
                return False
            if step.argv and limits(step.argv):
                return True
        if any(
            operator in STDOUT_REDIRECTS
            and descriptor in ("", "1")
            and (target == "/dev/null" or not target.startswith("/dev/"))
            for operator, target, descriptor in step.redirects
        ):
            return True
    return False


def point_run(args, cwd):
    """pytest gets only named test files or node-ids, or prints information instead of running."""
    if INFORMATION & set(args):
        return True
    targets = [
        arg
        for before, arg in zip(["", *args], args)
        if before not in VALUE_OPTIONS and not arg.startswith("-")
    ]
    return any(arg.endswith(".py") or "::" in arg for arg in targets) and not any(
        os.path.isdir(os.path.join(cwd, arg)) for arg in targets
    )


def candidates(argv):
    """Command argv, including programs started by wrappers, but never split text arguments."""
    for start in pr_commands.positions(argv):
        part = [pr_commands.program(argv[start]), *argv[start + 1 :]]
        yield part
        if (
            part[0] in pr_commands.PRINTERS
            or tuple(part[:2]) in pr_commands.TEXT_COMMANDS
            or tuple(part[:3]) in pr_commands.TEXT_COMMANDS
            or tuple(part[:1]) in NAMING
            or tuple(part[:2]) in NAMING
            or PYTHON.fullmatch(part[0]) and part[1:3] == ["-m", "pip"]
        ):
            break


def unbounded(command, depth=0):
    """The text of the command without the steps whose output the command itself bounds."""
    steps = pr_commands.variable_steps(command) if depth < pr_commands.MAX_DEPTH else None
    # A shell that reads its commands from stdin runs a heredoc body, which the steps do not hold.
    if steps is None or pr_commands.parse(command).stdin_shells:
        return command
    texts = []
    for index, step in enumerate(steps):
        if not bounded(steps, index):
            texts.append(shlex.join(step.argv))
        texts += [unbounded(body, depth + 1) for body in step.substitutions]
    return "\n".join(texts)


try:
    payload = json.load(sys.stdin)
    command = payload["tool_input"]["command"]
except (json.JSONDecodeError, KeyError, TypeError):
    raise SystemExit(0)
cwd = payload.get("cwd")
if not isinstance(cwd, str) or not cwd:
    cwd = os.path.dirname(os.path.dirname(os.environ["PROJECT_JSON"]))
if not isinstance(command, str) or "test_summary.py" in command:
    raise SystemExit(0)
try:
    with open(os.environ["PROJECT_JSON"], encoding="utf-8") as source:
        gates = json.load(source).get("qa_gate_commands", [])
except (OSError, ValueError, AttributeError):
    gates = []

parsed = pr_commands.parse(unbounded(command))
runnable = [part for argv in parsed.commands for part in candidates(argv)]
for gate in gates:
    parts = pr_commands.parse(gate).commands if isinstance(gate, str) else []
    if parts and all(
        any(
            text[: len(part)] == [pr_commands.program(part[0]), *part[1:]]
            for text in runnable
        )
        or any(" ".join(part) in fragment for fragment in parsed.opaque)
        for part in parts
    ):
        raise SystemExit(2)
for argv in runnable:
    text = " ".join(argv)
    pytest = argv[0] == "pytest" or (
        PYTHON.fullmatch(argv[0]) and argv[1:3] == ["-m", "pytest"]
    )
    if pytest and not point_run(argv[1 if argv[0] == "pytest" else 3 :], cwd):
        raise SystemExit(2)
    if (
        PYTHON.fullmatch(argv[0])
        and argv[1:3] == ["-m", "unittest"]
        and not UNITTEST_TEST.search(text)
    ):
        raise SystemExit(2)
# Interpreter code, an incomplete shell command or dynamic shell stdin cannot be classified
# as literal text: keep the conservative full-run check for these opaque fragments.
for text in parsed.opaque:
    if PYTEST.search(text) and "::" not in text:
        raise SystemExit(2)
    if UNITTEST.search(text) and not UNITTEST_TEST.search(text):
        raise SystemExit(2)
' 2>&1 >/dev/null)"
STATUS=$?
if [ "$STATUS" -ne 0 ] && [ "$STATUS" -ne 2 ]; then
  echo "[hook-check-crashed] Невозможно проверить ограниченный прогон: ошибка Python или общего shell-парсера pr_commands.py." >&2
  printf '%s\n' "$CRASH" >&2
  exit 2
fi
if [ "$STATUS" -eq 2 ]; then
  echo "[unbounded-check] Заблокировано: полносьютный тестовый/quality-gate прогон без bounded-враппера раздувает историю dispatch-сессии. Оберни вызов:" >&2
  echo "  python .harness/skills/qa-gate/scripts/test_summary.py -- bash -lc '<исходная команда>'" >&2
  echo "(PowerShell-эквивалент — .harness/skills/qa-gate/SKILL.md). Не блокируются: вывод, который ограничивает сама команда ('| tail -20', '> файл'), и точечный прогон — pytest с файлами тестов или node-id '::' без каталогов, полный dotted-путь unittest." >&2
  exit 2
fi

exit 0
