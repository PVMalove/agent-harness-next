#!/bin/bash
# The only entry point of the hooks: `guard.sh <runtime> <event> [json]`, the event comes on stdin.
# The settings file of every AI runs this command; guard.py decides and answers in its protocol.
# Only exit codes 0 and 2 come from a decision. Without Python, or when the interpreter fails, no
# rule has run: an action that has not started yet is refused, a finished one is only reported.
# `json` marks an AI that reads a refusal from JSON on stdout and treats any other exit code than 0
# as a broken hook, which lets the action through.
DIR="$(cd "$(dirname "$0")" && pwd)"
PY="$(command -v python3 || command -v python)"
if [ -n "$PY" ]; then
  "$PY" -I -X utf8 "$DIR/guard.py" "$@"
  CODE=$?
  if [ "$CODE" -eq 0 ] || [ "$CODE" -eq 2 ]; then
    exit "$CODE"
  fi
  REASON="[internal-error] hooks: guard.py завершился с кодом $CODE. Переустановите hooks: harness update <repo>; нужен Python 3.9+."
else
  REASON="[internal-error] hooks: Python 3.9+ не найден, действие нельзя проверить."
fi
echo "$REASON" >&2
if [ "$2" != "PreToolUse" ]; then
  echo '{}' # Gemini CLI and Antigravity read JSON even from an answer without a decision.
  exit 0
fi
if [ "$3" = "json" ]; then
  printf '{"decision":"deny","reason":"%s"}\n' "$REASON"
  exit 0
fi
exit 2
