#!/bin/bash
# PreToolUse(Bash): require QA evidence for the checkout supplying the PR branch.
# Verdict envelope (hook-envelope.sh, then hook_response.py): reruns this script, answers with the
# JSON verdict and the exit code of the hook policy. Without Python or the helpers the script below
# decides alone.
[ -f "$(dirname "$0")/hook-envelope.sh" ] && . "$(dirname "$0")/hook-envelope.sh" require-qa-gate
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PY="$(command -v python3 || command -v python)"
if [ -z "$PY" ]; then
  echo "Невозможно проверить отметку qa-gate: Python 3.9+ не найден." >&2
  exit 2
fi
exec "$PY" "$SCRIPT_DIR/qa-gate-state.py" require
