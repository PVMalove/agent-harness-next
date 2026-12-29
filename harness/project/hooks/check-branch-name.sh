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
import json, os, re, sys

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
for text in parsed.opaque:
    if re.search(r"\bgit\b[^\n;|&]*\b(checkout|switch)\b[^\n;|&]*\s-", text):
        sys.stderr.write("[branch-name] Не удалось разобрать git-команду создания ветки.\n")
        sys.exit(2)
branch = ""
for argv in parsed.commands:
    for start in pr_commands.positions(argv):
        words = argv[start + 1 :]
        if pr_commands.program(argv[start]) != "git" or words[:1] not in (["checkout"], ["switch"]):
            continue
        for option, value in zip(words[1:], words[2:]):
            if option == "--":
                break
            if option in CREATE[words[0]]:
                branch = branch or value
sys.stdout.write(branch + "\t" + cwd_out)
')" || exit 2

BRANCH="${BRANCH_AND_CWD%%	*}"
PAYLOAD_CWD="${BRANCH_AND_CWD#*	}"

if printf '%s' "$BRANCH" | grep -qxE 'release/[0-9]+\.[0-9]+'; then
  exit 0
fi

if [ -n "$BRANCH" ]; then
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

  if ! echo "$BRANCH" | grep -qE "$PATTERN"; then
    echo "[branch-name] Ветка '$BRANCH' не соответствует branch_pattern из .harness/project.json ('$PATTERN', .harness/instructions/git-workflow.md)." >&2
    exit 2
  fi

  # Pattern match alone only proves the branch name has the right shape - confirm the ID it
  # encodes is a real registered issue, not a made-up number. tracker-issue.py addresses the issue
  # through the project tracker resolver and skips a local tracker or a missing gh/glab.
  ID=$(echo "$BRANCH" | grep -oE '[0-9]+' | head -n1)
  if [ -n "$ID" ]; then
    "$PY" "$SCRIPT_DIR/tracker-issue.py" "$REPO_DIR" "$ID" "$BRANCH" || exit 2
  fi
fi

exit 0
