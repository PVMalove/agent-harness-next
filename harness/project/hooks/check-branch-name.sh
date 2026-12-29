#!/bin/bash
# PreToolUse(Bash): enforces the branch_pattern from .harness/project.json, and that the
# numeric ID it encodes is a real, registered tracker issue ("Issue First", .harness/instructions/git-workflow.md).
# The release branch of line X.Y (`release/X.Y`) is not an issue branch: its name is accepted
# without branch_pattern and without a tracker lookup.
# Verdict envelope (hook-envelope.sh, then hook_response.py): reruns this script, answers with the
# JSON verdict and the exit code of the hook policy. Without Python or the helpers the script below
# decides alone.
[ -f "$(dirname "$0")/hook-envelope.sh" ] && . "$(dirname "$0")/hook-envelope.sh" check-branch-name
INPUT=$(cat)
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PY="$(command -v python3 || command -v python)"
if [ -z "$PY" ]; then
  echo "Невозможно проверить имя ветки: Python 3.9+ не найден." >&2
  exit 2
fi

BRANCH_AND_CWD="$(printf '%s' "$INPUT" | HOOK_DIR="$SCRIPT_DIR" "$PY" -I -X utf8 -c '
import json, os, re, subprocess, sys

# Share the shell parser with the other project hooks; do not write runtime bytecode.
sys.dont_write_bytecode = True
sys.path.insert(0, os.environ["HOOK_DIR"])
try:
    import pr_commands
    if getattr(pr_commands, "MODULE_COMPLETE", False) is not True:
        raise ImportError("pr_commands.py is truncated")
except ImportError as exc:
    sys.stderr.write(f"[branch-name] Невозможно проверить имя ветки: {exc}\n")
    sys.exit(2)
try:
    data = json.load(open(0, encoding="utf-8"))
except (ValueError, OSError, UnicodeDecodeError) as exc:
    sys.stderr.write(f"[branch-name] Не удалось разобрать входной JSON хука: {exc}\n")
    sys.exit(2)
if not isinstance(data, dict):
    sys.stderr.write("[branch-name] Входной JSON хука должен быть объектом.\n")
    sys.exit(2)
cwd = data.get("cwd")
cwd_out = cwd if isinstance(cwd, str) else ""
tool_input = data.get("tool_input")
cmd = tool_input.get("command", "") if isinstance(tool_input, dict) else ""
if not isinstance(cmd, str):
    sys.stdout.write("\t" + cwd_out)
    sys.exit(0)
# Only the argv of the git call itself: options of the next command and heredoc text are not its own.
parsed = pr_commands.parse(pr_commands.expand_literals(cmd))
CREATE = {
    "checkout": ("-b", "-B"),
    "switch": ("-c", "-C", "--create", "--force-create"),
}
# Global options of git that take the next word as their value.
VALUE_OPTIONS = {
    "-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--super-prefix",
    "--attr-source",
}


def repository(location=()):
    """The common Git directory that git with these options works in; "" when git cannot tell."""
    project = os.environ.get("GEMINI_PROJECT_DIR") or os.environ.get("CLAUDE_PROJECT_DIR")
    start = (cwd_out if location else project) or cwd_out or project or "."
    query = ["rev-parse", "--path-format=absolute", "--git-common-dir"]
    try:
        answer = subprocess.run(
            ["git", *location, *query], cwd=start, capture_output=True, text=True, timeout=10
        )
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return ""
    return os.path.realpath(answer.stdout.strip()) if answer.returncode == 0 else ""


def created(words):
    """Names of the branches that git with these arguments creates in the project."""
    index = 0
    location = []
    while index < len(words) and words[index].startswith("-"):
        size = 2 if words[index] in VALUE_OPTIONS else 1
        if words[index].startswith(("-C", "--git-dir", "--work-tree")):
            location += words[index : index + size]
        index += size
    options = CREATE.get(words[index]) if index < len(words) else None
    if options is None:
        return
    # `git -C <path>` may name another repository, which has its own branch names.
    if location and (repository(location) or "unknown") != repository():
        return
    rest = words[index + 1 :]
    for option, value in zip(rest, [*rest[1:], ""]):
        if option == "--":
            break
        name, _, attached = option.partition("=")
        if option in options:
            yield value
        elif name in options and name.startswith("--"):
            yield attached


# Inline interpreter code is text for this check; other opaque text may still create a branch.
for text in parsed.opaque:
    if text in parsed.code:
        continue
    for part in re.split(r"[\n;|&]", text):
        words = part.split()
        for action, options in CREATE.items():
            if "git" in part and action in words and any(
                word.startswith(options) for word in words[words.index(action) + 1 :]
            ):
                sys.stderr.write("[branch-name] Не удалось разобрать git-команду создания ветки.\n")
                sys.exit(2)
branches = [
    branch
    for argv in parsed.commands
    for start in pr_commands.positions(argv)
    if pr_commands.program(argv[start]) == "git"
    for branch in created(argv[start + 1 :])
    if branch
]
sys.stdout.write("\n".join(dict.fromkeys(branches)) + "\t" + cwd_out)
')" || exit 2

# One name per line: a command may create several branches.
BRANCHES="${BRANCH_AND_CWD%%	*}"
PAYLOAD_CWD="${BRANCH_AND_CWD#*	}"

BRANCHES="$(printf '%s\n' "$BRANCHES" | grep -vxE 'release/[0-9]+\.[0-9]+|')"

if [ -n "$BRANCHES" ]; then
  REPO_DIR="${GEMINI_PROJECT_DIR:-${CLAUDE_PROJECT_DIR:-${PAYLOAD_CWD:-.}}}"
  PROJECT_JSON="$REPO_DIR/.harness/project.json"
  PATTERN=""
  if [ -f "$PROJECT_JSON" ]; then
    PATTERN="$("$PY" -I -X utf8 -c '
import json, sys
try:
    with open(sys.argv[1], encoding="utf-8") as f:
        data = json.load(f)
except (OSError, ValueError, UnicodeDecodeError) as exc:
    sys.stderr.write(f"[branch-name] Не удалось прочитать .harness/project.json: {exc}\n")
    sys.exit(2)
if not isinstance(data, dict):
    sys.stderr.write("[branch-name] .harness/project.json должен содержать JSON-объект.\n")
    sys.exit(2)
raw_pattern = data.get("branch_pattern", "")
if raw_pattern is not None and not isinstance(raw_pattern, str):
    sys.stderr.write("[branch-name] Поле branch_pattern в .harness/project.json должно быть строкой.\n")
    sys.exit(2)
sys.stdout.write(raw_pattern or "")
' "$PROJECT_JSON")" || exit 2
  fi
  PATTERN=${PATTERN:-^feature/issue-[0-9]+-.+}

  while IFS= read -r BRANCH; do
    if ! echo "$BRANCH" | grep -qE "$PATTERN"; then
      echo "[branch-name] Ветка '$BRANCH' не соответствует branch_pattern из .harness/project.json ('$PATTERN', .harness/instructions/git-workflow.md)." >&2
      exit 2
    fi

    # Pattern match alone only proves the branch name has the right shape - confirm the ID it
    # encodes is a real registered issue, not a made-up number. tracker-issue.py addresses the issue
    # through the project tracker resolver and skips a local tracker or a missing gh/glab.
    ID=$(echo "$BRANCH" | grep -oE '[0-9]+' | head -n1)
    if [ -n "$ID" ]; then
      "$PY" "$SCRIPT_DIR/tracker-issue.py" "$REPO_DIR" "$ID" "$BRANCH" </dev/null || exit 2
    fi
  done <<< "$BRANCHES"
fi

exit 0
