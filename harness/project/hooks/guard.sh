#!/bin/bash
# The only entry point of the hooks: `guard.sh <runtime> <event> [json]`, the event comes on stdin.
# The settings file of every AI runs this command; guard.py decides and answers in its protocol.
# Only exit codes 0 and 2 come from a decision. Without Python, or when the interpreter fails, no
# rule has run: an action that has not started yet is refused, a finished one is only reported.
# `json` marks an AI that reads a refusal from JSON on stdout and treats any other exit code than 0
# as a broken hook, which lets the action through.
DIR="$(cd "${0%[/\\]*}" && pwd)"
REASON="[internal-error] hooks: Python 3.9+ не найден, действие нельзя проверить."
# Python compiles the main script on every start, but reads an imported module from __pycache__.
START='import sys
if sys.version_info < (3, 9): sys.exit(3)
sys.path.insert(0, sys.argv.pop(1))
import guard
sys.exit(guard.main(sys.argv[1:]))'
# The agent can rewrite the virtual environment of the project, and the hook runs outside its sandbox.
# So the hook runs the interpreter that the environment links to, without packages (-S). A copy of
# Python inside an environment comes last: some systems have no other one. A relative directory of
# PATH is a directory of the project.
IFS=$'\n'
set -f
FOUND=($(type -aP python3 python))
COUNT=${#FOUND[@]}
for ((i = 0; i < ${#FOUND[@]}; i++)); do
  PY="${FOUND[i]}"
  case "$PY" in /*) ;; *) continue ;; esac
  if [ "$i" -lt "$COUNT" ] && [ -f "${PY%/*}/../pyvenv.cfg" ]; then
    REAL="$(readlink -f "$PY" 2>/dev/null)"
    if [ -z "$REAL" ] || [ -f "${REAL%/*}/../pyvenv.cfg" ]; then
      FOUND+=("$PY")
      continue
    fi
    PY="$REAL"
  fi
  "$PY" -I -S -X utf8 -c "$START" "$DIR" "$@"
  CODE=$?
  case "$CODE" in
    0 | 2) exit "$CODE" ;;
    3 | 49 | 126 | 127) ;; # Too old, a stub of Microsoft Store, not a program: the event is unread.
    *)
      REASON="[internal-error] hooks: guard.py завершился с кодом $CODE. Команду для починки покажет harness health <repo>."
      break
      ;;
  esac
done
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
