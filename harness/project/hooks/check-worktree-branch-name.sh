#!/bin/bash
# PreToolUse(EnterWorktree): same branch_pattern convention as check-branch-name.sh,
# extended to the native worktree tool (.harness/instructions/worktrees.md). The release branch
# of line X.Y (`release/X.Y`) is accepted without branch_pattern and without a tracker lookup.
# Verdict envelope (hook-envelope.sh, then hook_response.py): reruns this script, answers with the
# JSON verdict and the exit code of the hook policy. Without Python or the helpers the script below
# decides alone.
[ -f "$(dirname "$0")/hook-envelope.sh" ] && . "$(dirname "$0")/hook-envelope.sh" check-worktree-branch-name
INPUT=$(cat)

# Entering an existing worktree by path, or letting the tool assign a random name, isn't ticket
# branch creation - only check when a name was explicitly given.
NAME=$(echo "$INPUT" | grep -oE '"name"[[:space:]]*:[[:space:]]*"[^"]*"' | sed -E 's/.*"name"[[:space:]]*:[[:space:]]*"([^"]*)".*/\1/')

if printf '%s' "$NAME" | grep -qxE 'release/[0-9]+\.[0-9]+'; then
  exit 0
fi

if [ -n "$NAME" ]; then
  REPO_DIR="${CLAUDE_PROJECT_DIR:-.}"
  PROJECT_JSON="$REPO_DIR/.harness/project.json"
  PATTERN=$(grep -oE '"branch_pattern"[[:space:]]*:[[:space:]]*"[^"]*"' "$PROJECT_JSON" 2>/dev/null | sed -E 's/.*"branch_pattern"[[:space:]]*:[[:space:]]*"(.*)"/\1/')
  PATTERN=${PATTERN:-^feature/issue-[0-9]+-.+}

  if ! echo "$NAME" | grep -qE "$PATTERN"; then
    echo "[worktree-branch-name] Имя worktree/ветки '$NAME' не соответствует branch_pattern из .harness/project.json ('$PATTERN', .harness/instructions/git-workflow.md, .harness/instructions/worktrees.md)." >&2
    exit 2
  fi

  # Pattern match alone only proves the name has the right shape - confirm the ID it encodes is a
  # real registered issue, not a made-up number ("Issue First", .harness/instructions/git-workflow.md).
  # tracker-issue.py addresses the issue through the project tracker resolver and skips a local
  # tracker or a missing gh/glab.
  ID=$(echo "$NAME" | grep -oE '[0-9]+' | head -n1)
  if [ -n "$ID" ]; then
    PY="$(command -v python3 || command -v python)"
    if [ -z "$PY" ]; then
      echo "Невозможно проверить issue из имени '$NAME': Python 3.9+ не найден." >&2
      exit 2
    fi
    SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
    "$PY" "$SCRIPT_DIR/tracker-issue.py" "$REPO_DIR" "$ID" "$NAME" || exit 2
  fi
fi

exit 0
