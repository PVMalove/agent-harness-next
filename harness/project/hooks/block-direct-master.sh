#!/bin/bash
# PreToolUse(Bash): "Zero Direct Commits" from .harness/instructions/git-workflow.md, enforced deterministically.
# direct_commits.py checks each git commit/push in the checkout it runs in (git -C/--work-tree/
# --git-dir, a preceding cd, the payload cwd, then CLAUDE_PROJECT_DIR) and each push target ref.
# Protected: master, main, base_branch, integration/* and release/*; a push that only creates an
# absent integration/* or release/X.Y is allowed.
# Only its exit 0 with the word `allow` lets the command run, so a missing interpreter, any
# nonzero status or a partial copy of the helper blocks (fail closed).
# Verdict envelope (hook-envelope.sh, then hook_response.py): reruns this script, answers with the
# JSON verdict and the exit code of the hook policy. Without Python or the helpers the script below
# decides alone.
[ -f "$(dirname "$0")/hook-envelope.sh" ] && . "$(dirname "$0")/hook-envelope.sh" block-direct-master
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PY="$(command -v python3 || command -v python)"
if [ -z "$PY" ]; then
  echo "Невозможно проверить запрет прямого коммита: Python 3.9+ не найден." >&2
  exit 2
fi

VERDICT="$("$PY" "$SCRIPT_DIR/direct_commits.py")"
CODE=$?
if [ "$CODE" -eq 0 ] && [ "$VERDICT" = "allow" ]; then
  exit 0
fi
if [ "$CODE" -ne 2 ]; then
  echo "Zero Direct Commits: direct_commits.py не дал решения (код $CODE) — команда заблокирована." >&2
fi
exit 2
